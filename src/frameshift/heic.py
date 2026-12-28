"""HEIC files that match Apple's own conversion.

macOS uses the system encoder; elsewhere x265 gets Apple's tiling, chroma subsampling and
distribution of quality (heic_quant.py). EXIF, XMP and the ICC profile are kept, and the file
times become the time of capture.

``export_heic_copies`` serves the library: a new folder of copies, apart from the originals.
``convert_photos`` serves the converter window (heic_window.py) and the command line, which take
any photos and may write next to them: python -m frameshift.heic PHOTOS [-o FOLDER]
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import sys
import unicodedata
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import pillow_heif  # noqa: F401 - without it nothing here can work, so fail on import
from PIL import Image, UnidentifiedImageError

from . import decoder, heic_quant, i18n  # noqa: F401 - decoder registers HEIF and allows large panoramas
from .i18n import tr
from .models import RAW_EXTENSIONS
from .storage import inside

try:
    from . import heic_mac
except ImportError:  # not macOS, or PyObjC is not installed
    heic_mac = None

# Longest side in pixels, as in Finder's Convert Image; smaller photos are not enlarged.
SIZES = {"actual": None, "large": 1280, "medium": 640, "small": 320}
HEIC_EXTENSIONS = frozenset({".heic", ".heif", ".hif"})
# What the converter takes. A HEIC file has nothing to gain from it.
CONVERTIBLE = frozenset({".jpg", ".jpeg", ".jfif", ".png", ".tif", ".tiff", ".bmp", ".webp", ".gif"})
# Folders macOS shows as one file. Writing into them damages the photo library or the app.
PACKAGES = frozenset({".photoslibrary", ".photolibrary", ".aplibrary", ".app"})
WORKERS = min(4, os.cpu_count() or 1)

_EXIF_IFD, _ORIGINAL, _DIGITIZED, _MODIFIED = 0x8769, 0x9003, 0x9004, 0x0132


def capture_time(image: Image.Image, source: Path) -> float:
    """When the photo was taken, or the file's modification time if EXIF does not say."""
    try:
        exif = image.getexif()
        details = exif.get_ifd(_EXIF_IFD)
        values = (details.get(_ORIGINAL), details.get(_DIGITIZED), exif.get(_MODIFIED))
    except Exception:  # damaged EXIF must not stop the export
        values = ()
    for value in values:
        text = str(value or "").replace("\0", "").strip()
        for pattern in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y:%m:%d"):
            try:
                return datetime.strptime(text, pattern).timestamp()
            except (ValueError, OSError, OverflowError):
                continue
    return source.stat().st_mtime


def set_file_times(path: Path, timestamp: float) -> None:
    """Modification and creation time. macOS moves the creation time back by itself."""
    os.utime(path, (timestamp, timestamp))
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.SetFileTime.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 3]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_WRITE_ATTRIBUTES, not shared, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
    handle = kernel.CreateFileW(str(path), 0x0100, 0, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        return  # the creation time is a convenience; the copy itself is complete
    try:
        ticks = int((timestamp + 11_644_473_600) * 10_000_000)  # 100 ns since 1601
        created = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
        kernel.SetFileTime(handle, ctypes.byref(created), None, None)
    finally:
        kernel.CloseHandle(handle)


def tile_size(size: tuple[int, int]) -> int:
    """Apple's rule: no tiles below 1024 pixels, then 512, and 1024 for large photos."""
    width, height = size
    if max(width, height) < 1024:
        return 0
    tile = 512
    # Apple changes to 1024 at 64 tiles. Double again for huge images, because decoders
    # usually accept fewer than 1000 tiles.
    while -(-width // tile) * -(-height // tile) >= (64 if tile == 512 else 900):
        tile *= 2
    return tile


def _save_x265(image: Image.Image, target: Path, max_size: int | None, quality: int | None) -> None:
    exif = image.info.get("exif")
    if not exif and len(tags := image.getexif()):
        exif = tags.tobytes()
    icc = image.info.get("icc_profile")
    xmp = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp")
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8")
    if image.mode not in ("RGB", "RGBA", "L", "LA", "I;16"):
        image = image.convert("RGBA" if "A" in image.mode or "transparency" in image.info else "RGB")
    if max_size and max(image.size) > max_size:
        scale = max_size / max(image.size)
        # Of the usual filters, bilinear comes closest to Finder's result.
        image = image.resize([max(1, round(side * scale)) for side in image.size], Image.Resampling.BILINEAR)
    metadata = {"exif": exif, "icc_profile": icc, "xmp": xmp}
    strength = {"enc_params": heic_quant.encoder_params(image)} if quality is None else {"quality": quality}
    image.save(
        target, format="HEIF", chroma=420, tile_size=tile_size(image.size), **strength,
        **{key: value for key, value in metadata.items() if value},
    )


def convert(
    source: Path, target: Path, max_size: int | None = None, quality: int | None = None, replace: bool = False
) -> str:
    """Write one HEIC file: "converted", or "copied" for a HEIF file that keeps its size.

    It appears under its name only when complete. An existing file is replaced only on request.
    ``quality`` (1-100 on x265's scale) gives up the match with Apple and always uses x265.
    """
    if target.exists() and not replace:
        raise FileExistsError(f"Destination already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".frameshift-{uuid.uuid4().hex}.tmp")
    try:
        with Image.open(source) as image:
            taken = capture_time(image, source)
            if source.suffix.lower() in HEIC_EXTENSIONS and not max_size:
                shutil.copyfile(source, temporary)  # encoding again would only lose quality
                state = "copied"
            else:
                image.load()  # a truncated file fails here
                if quality is not None or not (heic_mac and heic_mac.encode(source, temporary, max_size)):
                    # The system encoder gives no reason. x265 either works or explains.
                    _save_x265(image, temporary, max_size, quality)
                state = "converted"
        set_file_times(temporary, taken)
        if replace:
            temporary.replace(target)
        else:
            temporary.rename(target)
        return state
    finally:
        temporary.unlink(missing_ok=True)


def plan_outputs(
    files: list[tuple[Path, Path]], max_size: int | None = None, mark: str = ""
) -> list[tuple[Path, Path]]:
    """Give every (source, output folder) its own file, as (source, output) pairs.

    a.jpg becomes a.HEIC, or with a ``mark`` for its size "a Large.HEIC". When a.png wants that
    name too it becomes "a (2).HEIC", skipping names other sources need. Case, Unicode spelling
    and different paths to one folder do not make names different. Files on the disk are not
    considered, so the same photos always get the same names.
    """
    real = lru_cache(maxsize=None)(os.path.realpath)

    def key(folder: Path, name: str) -> str:
        return unicodedata.normalize("NFC", os.path.join(real(folder), name)).casefold()

    wanted = {}
    for source, folder in files:
        copied = source.suffix.lower() in HEIC_EXTENSIONS and not max_size
        same = os.path.normcase(os.path.join(real(source.parent), source.name))
        wanted.setdefault((same, real(folder)), (source, folder, source.suffix if copied else ".HEIC"))
    reserved = {key(folder, source.stem + mark + suffix) for source, folder, suffix in wanted.values()}
    used: set[str] = set()
    plan = []
    for source, folder, suffix in wanted.values():
        name, number = source.stem + mark + suffix, 1
        if key(folder, name) in used:
            while key(folder, name) in reserved:
                number += 1
                name = f"{source.stem}{mark} ({number}){suffix}"
        used.add(key(folder, name))
        reserved.add(key(folder, name))
        plan.append((source, folder / name))
    return plan


def raw_only(record: dict) -> bool:
    """RAW without a paired JPEG: developing it is the photographer's job, not the export's."""
    return Path(record["primary"]).suffix.lower() in RAW_EXTENSIONS


def new_folder(parent: Path, name: str) -> Path:
    """The first free name in ``parent``, so every export gets a folder of its own."""
    folder, number = parent / name, 1
    while folder.exists() or folder.is_symlink():
        number += 1
        folder = parent / f"{name} ({number})"
    return folder


def export_heic_copies(
    records: list[dict],
    source_root: Path,
    destination: Path,
    size: str = "actual",
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int, str], None] = lambda *_: None,
) -> dict:
    """Write HEIC copies into the new folder ``destination``, keeping the subfolders.

    One unreadable photo does not stop the others. Returns counts, the bytes of converted photos
    before and after, the RAW files skipped, and failures as (relative name, reason).
    """
    root, destination = Path(source_root).resolve(strict=True), Path(destination)
    if inside(destination, root) or inside(root, destination):
        raise ValueError("Source and destination must not overlap (ancestor relation)")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Destination already exists: {destination}")
    max_size = SIZES[size]
    skipped = [str(Path(r["primary"]).relative_to(root)) for r in records if raw_only(r)]
    sources = [Path(r["primary"]) for r in records if not raw_only(r)]
    plan = plan_outputs([(p, destination / p.relative_to(root).parent) for p in sources], max_size)
    report = {"converted": 0, "copied": 0, "before": 0, "after": 0, "raw": skipped, "failed": [], "cancelled": False}
    if not plan:
        return report
    destination.mkdir(parents=True)

    def work(source: Path, target: Path) -> str | None:
        return None if cancelled() else convert(source, target, max_size)

    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(work, source, target): (source, target) for source, target in plan}
        for done, job in enumerate(as_completed(jobs), 1):
            source, target = jobs[job]
            try:
                state = job.result()
            except Exception as error:  # any decoder or encoder error concerns this photo only
                report["failed"].append((str(source.relative_to(root)), str(error) or type(error).__name__))
            else:
                if state is None:
                    report["cancelled"] = True
                    continue
                report[state] += 1
                if state == "converted":
                    report["before"] += source.stat().st_size
                    report["after"] += target.stat().st_size
            progress(done, len(plan), source.name)
    report["failed"].sort()
    if not report["converted"] + report["copied"]:  # stopped at once: leave no empty folders behind
        for folder in (*sorted(destination.rglob("*"), reverse=True), destination):
            with suppress(OSError):
                folder.rmdir()
    return report


def collect_photos(inputs: list[Path], recursive: bool = True, warn: Callable[[str], None] = lambda _: None) -> list[Path]:
    """The photos to convert among files and folders, in order."""
    photos = []
    for item in map(Path, inputs):
        if item.is_file():
            if item.suffix.lower() in CONVERTIBLE:
                photos.append(item)
            else:
                warn(tr("不支持的格式，已忽略：{0}", item))
        elif not item.is_dir():
            warn(tr("路径不存在，已忽略：{0}", item))
        elif item.suffix.lower() in PACKAGES:
            warn(tr("不处理照片图库或 App 内部的文件，已忽略：{0}", item))
        else:
            photos += [
                path for path in sorted(item.glob("**/*" if recursive else "*"))
                if path.suffix.lower() in CONVERTIBLE and path.is_file()
                and not path.name.startswith("._")  # what macOS leaves on external disks
                and not any(Path(part).suffix.lower() in PACKAGES for part in path.relative_to(item).parts[:-1])
            ]
    return photos


def size_mark(size: str) -> str:
    """Tells a smaller version from the full one by its name, as Finder does."""
    return {"large": tr("大"), "medium": tr("中"), "small": tr("小")}.get(size, "")


def explain(error: Exception) -> str:
    if isinstance(error, UnidentifiedImageError):
        return tr("无法识别这张图片")
    if isinstance(error, FileNotFoundError):
        return tr("找不到文件")
    if isinstance(error, PermissionError):
        return tr("没有读取或写入权限")
    if "truncated" in str(error):
        return tr("文件不完整")
    return str(error) or type(error).__name__


def convert_photos(
    plan: list[tuple[Path, Path]],
    max_size: int | None = None,
    replace: bool = False,
    quality: int | None = None,
    jobs: int = WORKERS,
    cancelled: Callable[[], bool] = lambda: False,
    emit: Callable[[Path, str, Path, str], None] = lambda *_: None,
) -> dict[str, int]:
    """Convert the pairs from ``plan_outputs`` and count the results.

    ``emit(source, state, target, reason)`` reports "working" (from a worker thread), then
    "converted", "skipped" (the file exists) or "failed". Photos not begun when ``cancelled``
    turns true are not reported.
    """
    counts = {"converted": 0, "skipped": 0, "failed": 0}

    def work(source: Path, target: Path) -> str | None:
        if cancelled():
            return None
        emit(source, "working", target, "")
        if target.exists() and not replace:
            return "skipped"
        return convert(source, target, max_size, quality, replace)

    with ThreadPoolExecutor(jobs) as pool:
        running = {pool.submit(work, source, target): (source, target) for source, target in plan}
        for job in as_completed(running):
            source, target = running[job]
            try:
                state, reason = job.result(), ""
            except Exception as error:  # any decoder or encoder error concerns this photo only
                state, reason = "failed", explain(error)
            if state is not None:
                counts[state] += 1
                emit(source, state, target, reason)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="frameshift --heic" if getattr(sys, "frozen", False) else "python -m frameshift.heic",
        description="Convert photos to HEIC as Apple does, keeping metadata and the time of capture.",
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="Photos or folders")
    parser.add_argument("-o", "--output", type=Path, help="Folder for the HEIC files (default: next to each photo)")
    parser.add_argument("-s", "--size", choices=list(SIZES), default="actual",
                        help="Longest side: actual (default), large 1280, medium 640, small 320")
    parser.add_argument("-q", "--quality", type=int,
                        help="1-100 on x265's scale, instead of the match with Apple")
    parser.add_argument("-r", "--recursive", action="store_true", help="Include subfolders")
    parser.add_argument("-j", "--jobs", type=int, help=f"Photos converted at once (default: {WORKERS})")
    parser.add_argument("--overwrite", action="store_true", help="Replace HEIC files that already exist")
    parser.add_argument("--delete-source", action="store_true",
                        help="Permanently delete each photo after it was converted")
    options = parser.parse_args(argv)
    if options.delete_source and SIZES[options.size]:
        parser.error("--delete-source needs the actual size, or the full-size photos would be lost")
    for stream in (sys.stdout, sys.stderr):  # a file name the console encoding lacks must not stop the run
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    i18n.use(i18n.resolve())
    photos = collect_photos(options.inputs, options.recursive, lambda text: print(text, file=sys.stderr))
    if not photos:
        print(tr("没有找到支持的照片"))
        return 1
    plan = plan_outputs([(p, options.output or p.parent) for p in photos], SIZES[options.size],
                        mark := size_mark(options.size))
    for source, target in plan:
        if target.stem != source.stem + mark:
            print(tr("{0} 存为 {1}", source, target.name))
    done = 0
    undeleted = []

    def report(source: Path, state: str, target: Path, reason: str) -> None:
        nonlocal done
        if state == "working":
            return
        done += 1
        text = {"converted": tr("已转换"), "skipped": tr("已跳过，同名的 HEIC 已存在"), "failed": reason}[state]
        print(f"{done}/{len(plan)}  {source.name}  {text}", flush=True,
              file=sys.stderr if state == "failed" else sys.stdout)
        if state == "converted" and options.delete_source:
            try:
                source.unlink()
            except OSError as error:
                undeleted.append(source)
                print(tr("未能删除 {0}：{1}", source, error), file=sys.stderr)

    counts = convert_photos(
        plan, SIZES[options.size], options.overwrite,
        None if options.quality is None else max(1, min(100, options.quality)),
        options.jobs if options.jobs and options.jobs > 0 else WORKERS, emit=report,
    )
    print(tr("转换完成：成功 {0}，跳过 {1}，失败 {2}", *counts.values()))
    return 1 if counts["failed"] or undeleted else 0


if __name__ == "__main__":
    raise SystemExit(main())

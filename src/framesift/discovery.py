"""Find photos and pair unambiguous same-directory RAW＋JPEG files."""

from __future__ import annotations

import os
import stat
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from .metadata import pairing_conflicts
from .models import IMAGE_EXTENSIONS, JPEG_EXTENSIONS, RAW_EXTENSIONS, Asset, path_id

# Library packages look like one file in Finder but are folders full of managed originals,
# previews and thumbnails. They are skipped below the chosen root, like hidden folders.
MACOS_PACKAGES = {".photoslibrary", ".migratedphotolibrary", ".aplibrary", ".lrdata", ".app"}


def _package(entry: os.DirEntry) -> bool:
    return sys.platform == "darwin" and os.path.splitext(entry.name)[1].lower() in MACOS_PACKAGES


def _hidden(entry: os.DirEntry) -> bool:
    """Dot names (including macOS "._" sidecars) everywhere, plus the platform's hidden flag.
    On Windows the attributes come from the cached directory listing, with no extra stat."""
    if entry.name.startswith("."):
        return True
    if sys.platform == "win32":
        return bool(entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
    if sys.platform == "darwin":
        return bool(getattr(entry.stat(follow_symlinks=False), "st_flags", 0) & stat.UF_HIDDEN)
    return False


def _walk(root: str, recursive: bool, cancelled: Callable[[], bool], on_error: Callable[[str], None]):
    """Yield (directory, filename) pairs. os.scandir reuses cached directory-entry types,
    so the walk needs no extra stat call per file on Windows. Symlinks are never followed
    or listed. Hidden files and folders below the chosen root are skipped; the root itself
    is scanned even if hidden, because the user picked it."""
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                children = list(entries)
        except OSError as exc:
            on_error(str(exc))
            continue
        subdirectories = []
        for entry in children:
            if cancelled():
                return
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if not _hidden(entry) and not _package(entry):
                        subdirectories.append(entry.path)
                elif (
                    os.path.splitext(entry.name)[1].lower() in IMAGE_EXTENSIONS
                    and entry.is_file(follow_symlinks=False)
                    and not _hidden(entry)
                ):
                    yield directory, entry.name
            except OSError as exc:
                on_error(str(exc))
        if recursive:
            pending.extend(sorted(subdirectories, reverse=True))


def discover(
    root: Path,
    recursive: bool = True,
    cancelled: Callable[[], bool] = lambda: False,
    on_error: Callable[[str], None] = lambda _: None,
) -> list[Asset]:
    """Pair only unambiguous same-directory names. Never follow directory/file symlinks.
    Hidden files and folders inside the root are not read."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("请选择一个存在的文件夹。")
    buckets: dict[tuple[str, str], list[Path]] = defaultdict(list)
    for directory, name in _walk(str(root), recursive, cancelled, on_error):
        path = Path(directory, name)
        buckets[(directory, path.stem.casefold())].append(path)
    if cancelled():
        return []
    assets = []
    for paths in buckets.values():
        paths.sort()
        raws = [p for p in paths if p.suffix.lower() in RAW_EXTENSIONS]
        jpegs = [p for p in paths if p.suffix.lower() in JPEG_EXTENSIONS]
        paired: set[Path] = set()
        # Same-stem pairing is a filename association, not proof of identical content.
        # Multiple RAWs/JPEGs are deliberately left separate for manual inspection.
        if len(raws) == 1 and len(jpegs) == 1 and not pairing_conflicts(jpegs[0], raws[0]):
            paired = {raws[0], jpegs[0]}
            assets.append(Asset((jpegs[0], raws[0]), jpegs[0], raws[0]))
        for path in paths:
            if path not in paired:
                assets.append(Asset((path,), path, path if path.suffix.lower() in RAW_EXTENSIONS else None))
    folders: dict[Path, Path] = {}
    for asset in assets:
        # Resolving asks the disk: once per folder instead of once per photo.
        parent = asset.primary.parent
        if parent not in folders:
            folders[parent] = parent.resolve()
        asset.__dict__["id"] = path_id(asset.primary, folders[parent])
    return sorted(assets, key=lambda a: str(a.primary).casefold())

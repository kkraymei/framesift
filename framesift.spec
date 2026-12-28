"""Native, offline, one-directory distribution; macOS also gets an app bundle."""

import os
import re
import sys
import sysconfig
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

project_root = Path(SPECPATH)
# A developer's PATH can contain unrelated ICU builds (for example Poppler or
# Conda). Qt on Windows imports the unversioned *system* ICU API. Letting the
# dependency scanner collect an incompatible icuuc.dll breaks a frozen app even
# though the same app works in Python. Build against a minimal Windows PATH;
# package-specific native libraries are still collected by their own hooks.
if sys.platform == "win32":
    windows_root = Path(os.environ.get("SystemRoot", "C:/Windows"))
    python_root = Path(sys.executable).parent
    os.environ["PATH"] = os.pathsep.join(
        str(path) for path in (python_root, python_root / "Scripts", windows_root / "System32", windows_root)
    )
resources = project_root / "src" / "framesift" / "resources"
windows_icon = resources / "framesift.ico"
macos_icon = resources / "framesift.icns"
lite = os.environ.get("FRAMESIFT_LITE") == "1"
with (project_root / "pyproject.toml").open("rb") as stream:
    package_data = tomllib.load(stream)["tool"]["setuptools"]["package-data"]["framesift"]
datas = [
    (str(resources.parent / name), (Path("framesift") / name).parent.as_posix())
    for name in package_data
    if not (lite and name.startswith("resources/models/"))
]
for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md", "QUICKSTART.txt"):
    datas.append((str(project_root / notice), "."))
for license_name in ("GPL-3.0-only.txt", "LGPL-3.0-only.txt", "Apache-2.0.txt"):
    datas.append((str(project_root / "licenses" / license_name), "licenses"))
for directory in (Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))):
    if (directory / "LICENSE.txt").is_file():
        datas.append((str(directory / "LICENSE.txt"), "licenses/python"))
        break
else:
    raise FileNotFoundError("CPython LICENSE.txt is missing from this Python installation")
binaries = []
hiddenimports = ["framesift.__main__"]

# Optional decoders can be imported lazily by the application. Include their
# native libraries and package data whenever installed in the build environment.
for package in ("rawpy", "pillow_heif"):
    if find_spec(package) is not None:
        package_datas, package_binaries, package_imports = collect_all(package)
        datas.extend(package_datas)
        binaries.extend(package_binaries)
        hiddenimports.extend(package_imports)

# Preserve wheel metadata, including bundled license/notice files. Optional
# distributions may be absent when building a base-format-only installation.
distributions = (
    "Pillow",
    "numpy",
    "opencv-python-headless",
    "rawpy",
    "pillow-heif",
    "pyobjc-core",
    "pyobjc-framework-Cocoa",
    "pyobjc-framework-Quartz",
    "PySide6-Essentials",
    "shiboken6",
    "platformdirs",
    "ExifRead",
    "onnxruntime",
    "orjson",
)
for name in distributions:
    if lite and name == "onnxruntime":
        continue
    try:
        datas.extend(copy_metadata(name))
    except PackageNotFoundError:
        pass

a = Analysis(
    [str(project_root / "main.py")],
    pathex=[str(project_root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=(["onnxruntime"] if lite else []) + [
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
    ],
    noarchive=False,
)
if sys.platform == "win32":
    # Hooks collect these for any Qt or OpenCV program, but nothing here loads them: video files,
    # software OpenGL, Qt Quick, PDF images and the on-screen keyboard. They link only to each other.
    unused = re.compile(
        r"opencv_videoio_ffmpeg.*|opengl32sw|Qt6(Quick|Qml.*|OpenGL|Pdf|VirtualKeyboard)"
        r"|qpdf|qtvirtualkeyboardplugin|qdirect2d|qminimal",
        re.IGNORECASE,
    )
    a.binaries = [entry for entry in a.binaries if not unused.fullmatch(Path(entry[0]).stem)]
    # The interface is Chinese or English. desktop.py loads this one; English needs none.
    a.datas = [entry for entry in a.datas if Path(entry[0]).parent.name != "translations"
               or Path(entry[0]).name == "qtbase_zh_CN.qm"]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="framesift",
    icon=str(windows_icon) if sys.platform == "win32" and windows_icon.is_file() else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=os.environ.get("FRAMESIFT_BUILD_CONSOLE") == "1",
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="framesift",
)



def minimum_macos(entries):
    """Newest macOS any bundled part needs. pip picks wheels for the build machine, so this
    depends on where the app is built and cannot be a constant.

    Linked libraries state it in their load commands. Python extension modules and PySide6's
    own ".abi3" support libraries do not count: PySide6 6.12 stamps them with the vendor's
    SDK version (26.0) although its wheel supports macOS 14. Wheel tags cover those."""
    from macholib.mach_o import LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
    from macholib.MachO import MachO

    versions = {(11, 0)}
    tags = [sysconfig.get_platform()]
    for name in distributions:
        try:
            tags += re.findall(r"^Tag: \S+-(macosx\S+)", distribution(name).read_text("WHEEL") or "", re.M)
        except PackageNotFoundError:
            pass
    for tag in tags:
        if match := re.match(r"macosx[-_](\d+)[._](\d+)", tag):
            versions.add((int(match[1]), int(match[2])))
    for _, source, kind in entries:
        if kind != "BINARY" or ".abi3." in Path(source).name:
            continue
        try:
            headers = MachO(source).headers
        except (OSError, ValueError):
            continue
        for header in headers:
            for command, details, _ in header.commands:
                if command.cmd == LC_BUILD_VERSION:
                    value = int(details.minos)
                elif command.cmd == LC_VERSION_MIN_MACOSX:
                    value = int(details.version)
                else:
                    continue
                versions.add((value >> 16, value >> 8 & 0xFF))
    return ".".join(map(str, max(versions)))


if sys.platform == "darwin":
    version = re.search(r'__version__\s*=\s*"([^"]+)"', (project_root / "src/framesift/__init__.py").read_text("utf-8"))[1]
    folder_access = (
        "FrameSift reads the photo folder you choose. Originals are never changed. "
        "FrameSift 需要读取你选择的照片文件夹，原图始终只读。"
    )
    app = BUNDLE(
        coll,
        name="FrameSift.app",
        icon=str(macos_icon) if macos_icon.is_file() else None,
        bundle_identifier="org.framesift.desktop",
        version=version,
        info_plist={
            "CFBundleDisplayName": "FrameSift",
            "CFBundleVersion": version,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": minimum_macos(a.binaries),
            "LSApplicationCategoryType": "public.app-category.photography",
            # Lets system file dialogs match the interface and offers both languages in
            # System Settings > General > Language & Region > Applications.
            "CFBundleDevelopmentRegion": "en",
            "CFBundleLocalizations": ["en", "zh-Hans"],
            # Accept folders dropped on the Dock icon, without becoming their default app.
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Photo Folder",
                    "CFBundleTypeRole": "Viewer",
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": ["public.folder"],
                }
            ],
            # Shown by macOS when it asks for access to these protected places.
            "NSDesktopFolderUsageDescription": folder_access,
            "NSDocumentsFolderUsageDescription": folder_access,
            "NSDownloadsFolderUsageDescription": folder_access,
            "NSRemovableVolumesUsageDescription": folder_access,
            "NSNetworkVolumesUsageDescription": folder_access,
        },
    )

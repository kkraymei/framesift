# FrameShift 1.0.0 — licensing and corresponding source

Copyright (c) 2026 FrameShift contributors.

FrameShift is free software distributed under the GNU Affero General Public
License, version 3 only (AGPL-3.0-only), without warranty. See LICENSE.
The complete application source, build scripts, model files and model
provenance for this release are available at
https://github.com/kkraymei/frameshift/tree/v1.0.0 .

Third-party works retain their own licenses. In a desktop distribution,
look under _internal on Windows and Linux, or inside the application bundle
on macOS, for the files described below.

## Models and font

- Ultralytics YOLO11s and YOLO11s-pose, exported to ONNX, AGPL-3.0.
- YuNet (OpenCV Zoo), MIT. MediaPipe Face Mesh, ViTPose and DINOv2-small,
  Apache-2.0. Model sources, hashes, conversion details and license texts
  are in frameshift/resources/models, including MODELS.md.
- Noto Sans CJK SC, SIL Open Font License 1.1, see frameshift/resources/OFL.txt.

## Runtime and libraries

- CPython and its bundled components: see licenses/python/LICENSE.txt in the desktop
  distribution and https://www.python.org/downloads/source/ .
- Qt, PySide6 Essentials and Shiboken6 are dynamically linked. The LGPL v3
  and GPL v3 texts are included under licenses. You may replace the shared
  libraries with compatible modified versions and reverse engineer the
  application to debug such modifications. See the installed package metadata
  for versions. Source archives are available from
  https://download.qt.io/archive/qt/ and https://download.qt.io/archive/QtForPython/ .
- Pillow, NumPy, OpenCV, platformdirs, ExifRead, ONNX Runtime, orjson, rawpy
  and pillow-heif, and PyObjC on macOS: see the respective .dist-info directories for package
  metadata, licensing information and bundled library notices.
- PyInstaller bootloader: GPL with the PyInstaller distribution exception.
  See https://pyinstaller.org/en/stable/license.html .

The Apache License 2.0 text for the applicable model components is in [licenses/Apache-2.0.txt](licenses/Apache-2.0.txt).

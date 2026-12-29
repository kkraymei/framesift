"""Zoomable photo view with synchronised navigation and preview-only overlays."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont, QImage, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .focus import focus_mask
from .i18n import tr
from .icons import paint_icon
from .widgets import ElidedLabel, Histogram, label  # noqa: F401  (Histogram re-exported for compatibility)

# Subject outline colours (RGBA) by category, drawn just outside the subject so its own
# edges stay visible. Every outline is a thin dashed line so the subject itself stays easy to
# read; the dominant subject's line is a little heavier, and a subject the frame cuts gets a
# red bar along each frame edge it runs into.
OUTLINE_COLOURS = {
    "人物": (255, 214, 10, 245),   # yellow
    "飞机": (90, 200, 250, 245),   # cyan
    "汽车": (191, 90, 242, 245),   # purple
    "动物": (48, 209, 88, 245),    # green
    "其他": (242, 242, 247, 235),  # white
}
OUTLINE_CUT = (255, 69, 58, 250)
OUTLINE_HALO = (0, 0, 0, 150)


class Outline(NamedTuple):
    box: list[float]
    colour: tuple
    main: bool = False
    sides: tuple[str, ...] = ()  # frame edges the subject is cut by


def outline_subjects(subject: dict | None, limit: int = 12) -> list[Outline]:
    """An outline for each confident detection, dominant subject first.

    A low-confidence first detection is a tentative guess, not a subject worth tracing.
    The same 0.4 score floor applies to it as to every other subject. Props and furniture
    are only traced when the photo's main subject is such an object itself.
    """
    from .fusion import PRINCIPAL
    from .review import touching
    from .subjects import category

    detections = (subject or {}).get("detections") or []
    found = []
    objects = not detections or category(detections[0].get("label", "")) not in PRINCIPAL
    for index, detection in enumerate(detections[:limit]):
        if detection.get("score", 0) < 0.4:
            continue
        if not objects and category(detection.get("label", "")) not in PRINCIPAL:
            continue
        box = detection["box"]
        left, top, right, bottom = box
        closeup = index == 0 and (right - left) * (bottom - top) >= 0.8
        sides = () if closeup else tuple(touching(box))
        colour = OUTLINE_COLOURS.get(category(detection.get("label", "")), OUTLINE_COLOURS["其他"])
        found.append(Outline(box, colour, index == 0, sides))
    return found


def _dashed(overlay: np.ndarray, points: np.ndarray, colour, thickness: int, on: float, off: float) -> None:
    """Stroke a closed polyline in ``on``-long dashes and ``off``-long gaps measured along its
    length, so a dash can turn a corner."""
    import cv2

    ring = np.asarray(points, np.float64).reshape(-1, 2)
    ring = np.vstack([ring, ring[:1]])
    along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(ring, axis=0).T))])
    total = along[-1]
    if total <= 0:
        return
    cap = thickness / 2  # round caps reach this far past each end: keep the gaps open
    for first in np.arange(0.0, total, on + off):
        first, last = first + cap, min(first + on, total) - cap
        if last <= first:
            continue
        inside = np.flatnonzero((along > first) & (along < last))
        at = np.concatenate([[first], along[inside], [last]])
        piece = np.column_stack([np.interp(at, along, ring[:, 0]), np.interp(at, along, ring[:, 1])])
        cv2.polylines(overlay, [np.rint(piece).astype(np.int32)], False, colour, thickness, cv2.LINE_AA)


def _cut_bars(overlay: np.ndarray, bounds, sides, thickness: int) -> None:
    """Red bars along the frame edges where a subject runs out of the picture."""
    import cv2

    h, w = overlay.shape[:2]
    left, top, right, bottom = bounds
    bar = max(3, thickness * 2)
    spans = {
        "left": ((0, top), (bar, bottom)),
        "right": ((w - 1 - bar, top), (w - 1, bottom)),
        "top": ((left, 0), (right, bar)),
        "bottom": ((left, h - 1 - bar), (right, h - 1)),
    }
    for side in sides:
        if side in spans:
            cv2.rectangle(overlay, *spans[side], OUTLINE_CUT, -1)


def draw_outlines(overlay: np.ndarray, rgb: np.ndarray, outlines) -> None:
    """Stroke each subject's outline onto an RGBA overlay of the same size as ``rgb``.

    On a plain background (sky, night, wall) the subject is separated from it and its
    silhouette is traced; elsewhere the detection box is drawn instead."""
    import cv2

    from .review import segment

    h, w = overlay.shape[:2]
    size = max(h, w)
    base = max(1, round(size / 900))  # half the old weight: 2 px on an 1800 px overlay
    on, off = max(6.0, size / 120), max(5.0, size / 180)
    lab = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2LAB).astype(np.float32)
    # Others first, so the dominant subject's heavier stroke stays on top where they overlap.
    for item in sorted((Outline(*item) for item in outlines), key=lambda item: item.main):
        thickness = base + max(1, round(base / 2)) if item.main else base  # 3 px vs 2 px at 1800 px
        left, top, right, bottom = np.rint(np.clip(item.box, 0, 1) * [w, h, w, h]).astype(int)
        right, bottom = max(left, right - 1), max(top, bottom - 1)
        found = segment(lab, item.box)
        if found is None:
            strokes = [np.array([[left, top], [right, top], [right, bottom], [left, bottom]])]
        else:
            pad = thickness + 2
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * thickness + 1,) * 2)
            mask = np.pad(found[0].astype(np.uint8), pad)
            contours, _ = cv2.findContours(cv2.dilate(mask, kernel), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            largest = max((cv2.contourArea(c) for c in contours), default=0)
            strokes = [c.reshape(-1, 2) + (left - pad, top - pad)
                       for c in contours if largest and cv2.contourArea(c) >= 0.03 * largest]
        # A dark halo under each stroke keeps every colour readable on bright and dark photos alike.
        for colour, width in ((OUTLINE_HALO, thickness + 2), (item.colour, thickness)):
            for points in strokes:
                _dashed(overlay, points, colour, width, on, off)
        if item.sides:
            _cut_bars(overlay, (left, top, right, bottom), item.sides, thickness)


# Camera AF point (RGBA): on the dominant subject; on or just beside another detected
# subject; clear of them all; or no subject detected to compare with.
AF_ON_MAIN = (48, 209, 88, 250)
AF_ON_OTHER = (255, 214, 10, 250)
AF_OFF_SUBJECT = (255, 149, 0, 250)
AF_UNKNOWN = (242, 242, 247, 240)


def af_marker(record: dict) -> tuple[list[float], tuple, tuple[float, float] | None] | None:
    """(point, colour, frame) for the camera AF point, coloured by the subject it is on.

    ``frame`` is the recorded normalised (width, height), or None when the file has no
    plausible size.  The marker remains a tuple so older callers can keep reading [0]/[1].
    """
    from .afpoint import relation

    af = record.get("af") or {}
    if not af.get("point"):
        return None
    found = relation(af, record.get("subject"))
    colour = AF_UNKNOWN if found is None else {
        "main": AF_ON_MAIN, "other": AF_ON_OTHER, "near": AF_ON_OTHER, "off": AF_OFF_SUBJECT,
    }[found[0]]
    try:
        width, height = (float(value) for value in af["frame"])
        frame = (width, height) if 0 < width <= 1 and 0 < height <= 1 else None
    except (KeyError, TypeError, ValueError):
        frame = None
    return af["point"], colour, frame


def draw_af(overlay: np.ndarray, marker) -> None:
    """A camera-style AF frame and centre dot at a normalised point.

    Uses the camera's recorded frame extents when present; files without a size keep the
    fixed-size square.  A two-item ``(point, colour)`` marker remains accepted.
    """
    import cv2

    (x, y), colour = marker[:2]
    frame = marker[2] if len(marker) > 2 else None
    h, w = overlay.shape[:2]
    size = max(h, w)
    if frame is not None:
        half_w, half_h = max(1, round(frame[0] * w / 2)), max(1, round(frame[1] * h / 2))
    else:
        half_w = half_h = max(8, round(size * 0.03))
    thickness = max(2, round(size / 600))
    cx, cy = round(x * w), round(y * h)
    corners = (cx - half_w, cy - half_h), (cx + half_w, cy + half_h)
    dot = max(2, thickness)
    for paint, extra in ((OUTLINE_HALO, 1), (colour, 0)):
        cv2.rectangle(overlay, *corners, paint, thickness + 2 * extra, cv2.LINE_AA)
        cv2.circle(overlay, (cx, cy), dot + extra, paint, -1, cv2.LINE_AA)


# Composition guides (RGBA): the thirds or centre grid, then each kind of line read from the
# photo, the vanishing point of converging lines and where the subject sits.
GUIDE_GRID = (255, 255, 255, 170)
GUIDE_COLOURS = {
    "diagonal": (255, 159, 10, 240),
    "triangle": (255, 105, 180, 240),
    "frame": (50, 220, 190, 240),
    "curve": (191, 90, 242, 240),
    "horizontal": (100, 210, 255, 240),
    "vertical": (100, 210, 255, 240),
    "leading": (255, 55, 95, 240),
    "symmetry": (48, 209, 88, 240),
    "reflection": (48, 209, 88, 240),
    "pattern": (255, 214, 10, 240),
}
GUIDE_POINT = (255, 214, 10, 250)


def draw_guides(overlay: np.ndarray, guides: dict) -> None:
    """Draw a photo's composition guides (normalised coordinates) onto an RGBA overlay."""
    import cv2

    h, w = overlay.shape[:2]
    # Bolder than subject outlines: the guides must still read in a small compare panel.
    thin = max(2, round(max(h, w) / 600))
    thick = max(3, round(max(h, w) / 240))

    def at(x, y):
        return round(x * (w - 1)), round(y * (h - 1))

    if guides.get("grid") == "thirds":
        for share in (1 / 3, 2 / 3):
            cv2.line(overlay, at(share, 0), at(share, 1), GUIDE_GRID, thin, cv2.LINE_AA)
            cv2.line(overlay, at(0, share), at(1, share), GUIDE_GRID, thin, cv2.LINE_AA)
    elif guides.get("grid") == "center":
        cv2.line(overlay, at(0.5, 0), at(0.5, 1), GUIDE_GRID, thin, cv2.LINE_AA)
        cv2.line(overlay, at(0, 0.5), at(1, 0.5), GUIDE_GRID, thin, cv2.LINE_AA)
    for kind, x1, y1, x2, y2 in guides.get("lines", []):
        cv2.line(overlay, at(x1, y1), at(x2, y2), GUIDE_COLOURS.get(kind, GUIDE_POINT), thick, cv2.LINE_AA)
    for kind, x, y in guides.get("points", []):
        if 0 <= x <= 1 and 0 <= y <= 1:
            cv2.circle(overlay, at(x, y), thick * 5, GUIDE_COLOURS.get(kind, GUIDE_POINT), thick, cv2.LINE_AA)
    if guides.get("point"):
        centre = at(*guides["point"])
        cv2.circle(overlay, centre, thick * 3, (0, 0, 0, 200), -1, cv2.LINE_AA)
        cv2.circle(overlay, centre, thick * 2, GUIDE_POINT, -1, cv2.LINE_AA)


def pil_to_qimage(image: Image.Image) -> QImage:
    rgb = image.convert("RGB")
    return QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()


class PhotoView(QGraphicsView):
    positionChanged = Signal(float, float, float)
    activated = Signal()
    regionSelected = Signal(object)
    broadcastFit = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.pixmap = QGraphicsPixmapItem()
        self.pixmap.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene().addItem(self.pixmap)
        self.overlay = QGraphicsPixmapItem()
        self.overlay.setZValue(2)
        self.scene().addItem(self.overlay)
        self._apply_theme()
        theme.theme.changed.connect(self._apply_theme)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.image = QImage()
        self.fit_mode = True
        self._syncing = False
        self._fitting = False
        self._roi_start = None
        self._roi_rect = None
        self.horizontalScrollBar().valueChanged.connect(self.broadcast)
        self.verticalScrollBar().valueChanged.connect(self.broadcast)

    def _apply_theme(self):
        self.setBackgroundBrush(theme.current().q("photo_bg"))

    @contextmanager
    def _view_change(self):
        # Scrollbar signals also fire during layout and transform changes. Only
        # completed user navigation should synchronize the other panels.
        syncing = self._syncing
        self._syncing = True
        try:
            yield
        finally:
            self._syncing = syncing

    def _set_fit_mode(self, enabled: bool):
        self.fit_mode = enabled
        # Fitting must use the final viewport size, without scrollbars appearing
        # and disappearing as the previous zoom transform is replaced.
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if enabled else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        self.setHorizontalScrollBarPolicy(policy)
        self.setVerticalScrollBarPolicy(policy)

    def set_image(self, image: QImage):
        with self._view_change():
            self.image = image
            pixmap = QPixmap.fromImage(image)
            # Scene coordinates represent source pixels, irrespective of image
            # DPR metadata; display DPR is applied explicitly by actual_size().
            pixmap.setDevicePixelRatio(1.0)
            self.pixmap.setPixmap(pixmap)
            self.overlay.setPixmap(QPixmap())
            self.scene().setSceneRect(self.pixmap.boundingRect())
            self.fit_image()

    def fit_image(self):
        if self._fitting:
            return
        self._fitting = True
        try:
            with self._view_change():
                self._set_fit_mode(True)
                if self.image.isNull():
                    return
                bounds = self.pixmap.boundingRect()
                viewport = self.viewport().rect()
                if viewport.width() <= 4 or viewport.height() <= 4:
                    return
                factor = min(
                    (viewport.width() - 4) / bounds.width(),
                    (viewport.height() - 4) / bounds.height(),
                )
                self.setTransform(QTransform.fromScale(factor, factor))
                self.centerOn(bounds.center())
        finally:
            self._fitting = False

    def actual_size(self):
        with self._view_change():
            self._set_fit_mode(False)
            # One source pixel per physical display pixel, including Retina/HiDPI screens.
            factor = 1.0 / self.devicePixelRatioF()
            self.setTransform(QTransform.fromScale(factor, factor))
        self.broadcast()

    def zoom_to(self, x: float, y: float):
        """1:1 view centred on a normalised point, without moving synchronised panels."""
        if self.image.isNull():
            return
        with self._view_change():
            self._set_fit_mode(False)
            factor = 1.0 / self.devicePixelRatioF()
            self.setTransform(QTransform.fromScale(factor, factor))
            self.centerOn(QPointF(x * self.image.width(), y * self.image.height()))

    def zoom_percent(self) -> float:
        return self.transform().m11() * self.devicePixelRatioF() * 100

    def resizeEvent(self, event):
        with self._view_change():
            super().resizeEvent(event)
            if self.fit_mode:
                self.fit_image()

    def showEvent(self, event):
        with self._view_change():
            super().showEvent(event)
            if self.fit_mode:
                self.fit_image()

    def wheelEvent(self, event):
        if self.image.isNull():
            return
        event.accept()
        delta = event.angleDelta().y()
        phase = event.phase()
        if phase == Qt.ScrollPhase.NoScrollPhase and event.pixelDelta().isNull():
            if delta:  # a plain wheel: one step per notch
                self.zoom_by(1.2 if delta > 0 else 1 / 1.2)
            return
        # Trackpads and smooth wheels send dozens of small events per movement, so a fixed
        # step per event would jump straight to the zoom limit.
        command = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if phase == Qt.ScrollPhase.NoScrollPhase or command:
            if delta and phase != Qt.ScrollPhase.ScrollMomentum:
                self.zoom_by(1.2 ** (delta / 120))
            return
        # Two fingers move the photo, as in Preview and Photos; pinching zooms.
        moved = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta() / 2
        for bar, distance in ((self.horizontalScrollBar(), moved.x()), (self.verticalScrollBar(), moved.y())):
            bar.setValue(bar.value() - distance)

    def zoom_by(self, factor: float):
        if self.image.isNull():
            return
        with self._view_change():
            self._set_fit_mode(False)
            if 0.01 <= self.transform().m11() * factor <= 32:
                self.scale(factor, factor)
        self.broadcast()

    def toggle_fit(self):
        if self.fit_mode:
            self.actual_size()
        else:
            self.fit_image()
            self.broadcast_fit()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.NativeGesture and not self.image.isNull():
            gesture = event.gestureType()
            if gesture == Qt.NativeGestureType.ZoomNativeGesture:
                self.zoom_by(max(0.5, 1 + event.value()))
                return True
            if gesture == Qt.NativeGestureType.SmartZoomNativeGesture:
                self.toggle_fit()  # double tap with two fingers
                return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        self.activated.emit()
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._roi_start = self.mapToScene(event.position().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        # Double-click toggles between fit and 100 %, like most photo viewers.
        self.toggle_fit()
        event.accept()

    def broadcast_fit(self):
        self.broadcastFit.emit()

    def mouseMoveEvent(self, event):
        if self._roi_start is not None:
            if self._roi_rect:
                self.scene().removeItem(self._roi_rect)
            rect = QRectF(self._roi_start, self.mapToScene(event.position().toPoint())).normalized()
            pen = QPen(theme.current().q("accent"), 2)
            pen.setCosmetic(True)
            self._roi_rect = self.scene().addRect(rect, pen)
            self._roi_rect.setZValue(3)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._roi_start is not None:
            rect = QRectF(self._roi_start, self.mapToScene(event.position().toPoint())).normalized()
            rect = rect.intersected(self.pixmap.boundingRect())
            self._roi_start = None
            if self._roi_rect:
                self.scene().removeItem(self._roi_rect)
                self._roi_rect = None
            if rect.width() >= 16 and rect.height() >= 16:
                width, height = self.image.width(), self.image.height()
                self.regionSelected.emit(
                    (rect.x() / width, rect.y() / height, rect.width() / width, rect.height() / height)
                )
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def broadcast(self, *_):
        if self._syncing or self.image.isNull():
            return
        center = self.mapToScene(self.viewport().rect().center())
        self.positionChanged.emit(
            self.transform().m11(), center.x() / self.image.width(), center.y() / self.image.height()
        )

    def sync(self, scale: float, x: float, y: float):
        if self.image.isNull():
            return
        with self._view_change():
            self._set_fit_mode(False)
            self.setTransform(QTransform.fromScale(scale, scale))
            self.centerOn(QPointF(x * self.image.width(), y * self.image.height()))

    def set_overlay(
        self, mode: str, focus: bool = False, sensitivity: float = 1.0, regions=None, outlines=None, guides=None,
        af=None,
    ):
        if self.image.isNull() or (mode == "none" and not focus and not outlines and not guides and not af):
            self.overlay.setPixmap(QPixmap())
            return
        # Preview overlays are separate graphics items; the underlying image is unchanged.
        reduced = self.image.scaled(
            min(1800, self.image.width()), min(1800, self.image.height()), Qt.AspectRatioMode.KeepAspectRatio
        )
        reduced = reduced.convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = (
            np.frombuffer(reduced.bits(), dtype=np.uint8)
            .reshape(reduced.height(), reduced.bytesPerLine())[:, : reduced.width() * 4]
            .reshape(reduced.height(), reduced.width(), 4)
        )
        rgb = pixels[:, :, :3]
        overlay = np.zeros_like(pixels)
        if mode == "regions" and regions:
            import cv2
            h, w = overlay.shape[:2]
            for bounds, colour in regions:
                x, y, right, bottom = np.rint(np.array(bounds)*[w,h,w,h]).astype(int)
                cv2.rectangle(overlay, (x,y), (right,bottom), colour, max(2, w//500))
        if mode == "heat":
            from .review import heat
            overlay[:, :, :3] = heat(rgb)
            overlay[:, :, 3] = 155
        if mode in ("high", "low"):
            channel_max = np.max(rgb, axis=2)
            mask = channel_max >= 250 if mode == "high" else channel_max <= 8
            overlay[mask] = (255, 69, 58, 165) if mode == "high" else (10, 132, 255, 165)
        if focus:
            overlay[focus_mask(rgb, sensitivity)] = (48, 209, 88, 235)
        if outlines:
            draw_outlines(overlay, rgb, outlines)
        if guides:
            draw_guides(overlay, guides)
        if af:
            draw_af(overlay, af)
        qim = QImage(
            overlay.tobytes(),
            reduced.width(),
            reduced.height(),
            reduced.width() * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()
        self.overlay.setPixmap(QPixmap.fromImage(qim))
        self.overlay.setScale(self.image.width() / reduced.width())


class _Badge(QWidget):
    """Mark + stars summary drawn in a panel header."""

    def __init__(self):
        super().__init__()
        self.mark = ""
        self.rating = 0
        self.setFixedSize(0, 18)

    def set_state(self, mark: str, rating: int):
        self.mark, self.rating = mark, rating
        self.setFixedWidth(12 * rating + (22 if mark else 0))  # an unmarked photo leaves the room to its name
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        x = self.width()
        for index in range(self.rating):
            x -= 12
            paint_icon(painter, "star.fill", QRectF(x, 3, 11, 11), p.q("yellow"))
        if self.mark:
            spec = {"keep": ("check.circle", "green"), "review": ("clock", "orange"), "ignore": ("xmark.circle", "secondary")}
            name, role = spec[self.mark]
            x -= 22
            paint_icon(painter, name, QRectF(x, 0, 18, 18), p.q(role), 1.9)


class PhotoPanel(QFrame):
    activated = Signal(object)
    regionSelected = Signal(object)

    def __init__(self, record: dict, parent=None):
        super().__init__(parent)
        self.record = record
        self.loading = False
        self.load_token = 0
        self.candidate = False  # kept in an earlier round, compared again in this one
        self.setObjectName("photoPanel")
        # Photos are compared at one size, however long the words above them are.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setProperty("active", False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QWidget()
        heading.setObjectName("photoHeading")
        row = QHBoxLayout(heading)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)
        # The same number as in the filmstrip, so a photo can be found in both.
        self.number = label("", "panelNumber")
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.number.hide()
        row.addWidget(self.number)
        name = Path(record["primary"]).name
        self.title = ElidedLabel(name, mode=Qt.TextElideMode.ElideMiddle)  # the number at the end tells photos apart
        self.title.setToolTip(name)
        self.title.setMinimumWidth(64)
        title_font = QFont(self.title.font())
        title_font.setWeight(QFont.Weight.DemiBold)
        self.title.setFont(title_font)
        row.addWidget(self.title, 1)
        self.role = label("", "panelRole")
        self.role.hide()
        row.addWidget(self.role)
        self.kind = label(record["kind"], "caption")
        row.addWidget(self.kind)
        self.score = ElidedLabel("", "caption")
        self.score.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.score.hide()
        row.addWidget(self.score)
        self.badge = _Badge()
        row.addWidget(self.badge)
        layout.addWidget(heading)
        self.view = PhotoView()
        layout.addWidget(self.view, 1)
        self.caption = label(tr("正在读取预览…"), "caption", wrap=True)
        self.caption.setContentsMargins(10, 4, 10, 6)
        layout.addWidget(self.caption)
        self.view.activated.connect(lambda: self.activated.emit(self))
        self.view.regionSelected.connect(lambda box: self.regionSelected.emit((self, box)))
        self.refresh()

    def refresh(self):
        self.badge.set_state(self.record.get("mark", ""), self.record.get("rating", 0))

    def set_score(self, text: str):
        self.score.setText(text)
        self.score.setVisible(bool(text))

    def set_number(self, number: int):
        self.number.setText(str(number))
        self.number.setVisible(number > 0)

    def set_active(self, active: bool):
        self.setProperty("active", active)
        names = [tr("当前")] * active + [tr("上轮保留")] * self.candidate
        self.role.setText(" · ".join(names))
        self.role.setVisible(bool(names))
        self.setAccessibleName(" · ".join([self.number.text(), self.title.text(), *names]))
        self.number.setProperty("active", active)
        self.number.style().unpolish(self.number)
        self.number.style().polish(self.number)
        self.style().unpolish(self)
        self.style().polish(self)


PANEL_STYLE = """
QFrame#photoPanel {{ background: {photo_bg}; border: 1px solid {separator}; border-radius: 10px; }}
QFrame#photoPanel[active="true"] {{ border: 2px solid {accent}; }}
QWidget#photoHeading {{ background: transparent; }}
QLabel[role="panelNumber"] {{ background: {secondary}; color: {photo_bg}; border-radius: 9px; min-width: 18px;
  max-width: 18px; min-height: 18px; max-height: 18px; font-size: 11px; font-weight: 700; }}
QLabel[role="panelNumber"][active="true"] {{ background: {accent}; color: {accent_text}; }}
QLabel[role="panelRole"] {{ color: {accent}; font-size: 11px; font-weight: 600; }}
"""


def panel_style() -> str:
    p = theme.current()
    return PANEL_STYLE.format(photo_bg=p.photo_bg, separator=p.separator, accent=p.accent,
                              accent_text=p.accent_text, secondary=p.secondary)

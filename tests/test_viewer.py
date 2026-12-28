from __future__ import annotations

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QTransform, QWheelEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from frameshift.viewer import PhotoView, pil_to_qimage


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def views(application):
    created = []

    def create(size=(640, 480), *, visible=True):
        view = PhotoView()
        created.append(view)
        view.resize(*size)
        if visible:
            view.show()
            application.processEvents()
        return view

    yield create
    for view in created:
        view.close()
        view.deleteLater()
    application.processEvents()


def image(size):
    result = QImage(*size, QImage.Format.Format_RGB888)
    result.fill(QColor("#659070"))
    return result


def assert_fitted(view):
    transform = view.transform()
    assert view.fit_mode
    assert transform.m11() > 0
    assert transform.m11() == pytest.approx(transform.m22())
    assert transform.m12() == transform.m21() == 0
    bounds = view.viewportTransform().mapRect(view.pixmap.boundingRect())
    viewport = QRectF(view.viewport().rect())
    assert viewport.contains(bounds), (viewport, bounds)
    assert bounds.width() / bounds.height() == pytest.approx(view.image.width() / view.image.height())
    # Containment alone would also accept a postage-stamp-sized image.
    assert min(viewport.width() - bounds.width(), viewport.height() - bounds.height()) <= 5
    assert abs(bounds.center().x() - viewport.center().x()) <= 1
    assert abs(bounds.center().y() - viewport.center().y()) <= 1


@pytest.mark.parametrize("image_size", [(1800, 1200), (1200, 1800), (1600, 1600)])
@pytest.mark.parametrize("view_size", [(700, 300), (240, 600), (400, 400)])
def test_fit_preserves_ratio_and_contains_full_image_after_resize(application, views, image_size, view_size):
    view = views(view_size)
    changes = QSignalSpy(view.positionChanged)
    view.set_image(image(image_size))
    application.processEvents()
    assert_fitted(view)
    view.resize(view_size[1], view_size[0])
    application.processEvents()
    assert_fitted(view)
    assert changes.count() == 0


def test_fit_discards_previous_nonuniform_scale_and_rotation(application, views):
    view = views()
    view.set_image(image((1800, 1200)))
    view.setTransform(QTransform().rotate(90).scale(2, 3))
    view.fit_image()
    application.processEvents()
    assert_fitted(view)


def test_hidden_image_fits_final_layout_on_show_and_reshow(application, views):
    window = QWidget()
    layout = QHBoxLayout(window)
    panels = [views(visible=False), views(visible=False)]
    for view, size in zip(panels, [(1800, 1200), (1200, 1800)]):
        layout.addWidget(view)
        view.set_image(image(size))
    try:
        window.resize(1100, 400)
        window.show()
        application.processEvents()
        for view in panels:
            assert_fitted(view)
        window.hide()
        window.resize(480, 700)
        window.show()
        application.processEvents()
        for view in panels:
            assert_fitted(view)
    finally:
        for view in panels:
            view.setParent(None)
        window.close()
        window.deleteLater()


def connect_panels(panels):
    def synchronize(source, scale, x, y):
        for target in panels:
            if target is not source:
                target.sync(scale, x, y)

    for panel in panels:
        panel.positionChanged.connect(lambda scale, x, y, source=panel: synchronize(source, scale, x, y))


def test_fit_all_synced_zoomed_panels_cannot_overwrite_other_fits(application, views):
    panels = [views((700, 300)), views((240, 600)), views((400, 400))]
    for panel, size in zip(panels, [(1800, 1200), (1200, 1800), (1600, 1600)]):
        panel.set_image(image(size))
    connect_panels(panels)
    panels[0].actual_size()
    application.processEvents()
    assert all(not panel.fit_mode for panel in panels)
    changes = [QSignalSpy(panel.positionChanged) for panel in panels]
    for panel in panels:
        panel.fit_image()
    application.processEvents()
    for panel in panels:
        assert_fitted(panel)
    for panel, size in zip(panels, [(260, 650), (650, 260), (300, 500)]):
        panel.resize(*size)
    application.processEvents()
    for panel in panels:
        assert_fitted(panel)
    assert all(spy.count() == 0 for spy in changes)


def test_replacing_zoomed_image_does_not_change_other_panel(application, views):
    panels = [views((700, 300)), views((240, 600))]
    for panel in panels:
        panel.set_image(image((1800, 1200)))
    connect_panels(panels)
    panels[0].actual_size()
    panels[0].centerOn(1300, 900)
    application.processEvents()
    other_transform = panels[1].viewportTransform()
    changes = [QSignalSpy(panel.positionChanged) for panel in panels]
    panels[0].set_image(image((900, 1700)))
    application.processEvents()
    assert_fitted(panels[0])
    assert panels[1].viewportTransform() == other_transform
    assert not panels[1].fit_mode
    assert all(spy.count() == 0 for spy in changes)


@pytest.mark.parametrize("image_dpr", [1.0, 2.0])
def test_actual_size_maps_source_pixels_to_physical_display_pixels(application, views, image_dpr):
    view = views()
    source = image((1800, 1200))
    source.setDevicePixelRatio(image_dpr)
    view.set_image(source)
    changes = QSignalSpy(view.positionChanged)
    view.actual_size()
    application.processEvents()
    assert not view.fit_mode
    assert view.pixmap.boundingRect() == QRectF(0, 0, source.width(), source.height())
    origin = view.viewportTransform().map(QPointF(0, 0))
    pixel = view.viewportTransform().map(QPointF(1, 1))
    assert (pixel.x() - origin.x()) * view.devicePixelRatioF() == pytest.approx(1)
    assert (pixel.y() - origin.y()) * view.devicePixelRatioF() == pytest.approx(1)
    assert changes.count() == 1
    scale = view.transform().m11()
    view.resize(300, 700)
    application.processEvents()
    assert not view.fit_mode
    assert view.transform().m11() == scale
    assert changes.count() == 1


def test_user_zoom_and_pan_still_synchronize_once(application, views):
    panels = [views(), views((300, 600))]
    for panel in panels:
        panel.set_image(image((1800, 1200)))
    connect_panels(panels)
    changes = [QSignalSpy(panel.positionChanged) for panel in panels]
    panels[0].actual_size()
    application.processEvents()
    assert [spy.count() for spy in changes] == [1, 0]
    event = QWheelEvent(
        QPointF(200, 200),
        QPointF(200, 200),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(panels[0].viewport(), event)
    application.processEvents()
    assert [spy.count() for spy in changes] == [2, 0]
    assert panels[0].transform() == panels[1].transform()
    panels[0].horizontalScrollBar().setValue(panels[0].horizontalScrollBar().value() + 40)
    assert [spy.count() for spy in changes] == [3, 0]
    assert panels[0].transform() == panels[1].transform()


def test_pil_conversion_keeps_decoded_orientation_and_pixels(views):
    source = Image.new("RGB", (60, 90), "red")
    source.putpixel((0, 0), (0, 255, 0))
    source.putpixel((59, 89), (0, 0, 255))
    converted = pil_to_qimage(source)
    view = views()
    view.set_image(converted)
    displayed = view.pixmap.pixmap().toImage()
    assert (displayed.width(), displayed.height()) == source.size
    assert displayed.pixelColor(0, 0) == QColor(0, 255, 0)
    assert displayed.pixelColor(59, 89) == QColor(0, 0, 255)
    assert source.getpixel((0, 0)) == (0, 255, 0)

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from frameshift.focus import focus_mask
from frameshift.viewer import PhotoView, pil_to_qimage


def fixture():
    image = Image.new("RGB", (480, 320), "#555555")
    draw = ImageDraw.Draw(image)
    for x in range(30, 450, 40):
        draw.rectangle((x, 40, x + 16, 280), fill="white")
    return image


def test_peak_mask_favors_sharp_edges_and_leaves_flat_areas_unmarked():
    sharp = focus_mask(np.asarray(fixture()))
    soft = focus_mask(np.asarray(fixture().filter(ImageFilter.GaussianBlur(5))))
    assert sharp.sum() > 100
    assert sharp.sum() > soft.sum() * 3
    assert not focus_mask(np.full((100, 100, 3), 120, dtype=np.uint8)).any()
    assert focus_mask(np.asarray(fixture()), 1.5).sum() >= focus_mask(np.asarray(fixture()), 0.7).sum()


def test_peaking_and_exposure_do_not_change_image():
    application = QApplication.instance() or QApplication([])
    view = PhotoView()
    image = pil_to_qimage(fixture())
    before = bytes(image.bits())
    view.set_image(image)
    view.set_overlay("none", focus=True)
    overlay = view.overlay.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(overlay.bits(), dtype=np.uint8).reshape(overlay.height(), overlay.bytesPerLine())
    assert pixels[:, 3::4].max() > 0
    assert bytes(view.image.bits()) == before
    view.set_overlay("high", focus=True)
    assert not view.overlay.pixmap().isNull()
    view.set_overlay("none")
    assert view.overlay.pixmap().isNull()
    assert bytes(image.bits()) == before
    view.close()
    application.processEvents()

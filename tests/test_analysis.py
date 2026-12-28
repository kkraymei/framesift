"""Image evidence tests use generated pixels and never require image files."""

import json
import math
import re

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from frameshift import analysis
from frameshift.analysis import analyze


def detailed_image(seed=17, size=(512, 384)):
    rng = np.random.default_rng(seed)
    width, height = size
    y, x = np.mgrid[:height, :width]
    rgb = np.stack(
        (40 + x / width * 140, 35 + y / height * 160, 70 + (x + y) / (width + height) * 100), axis=-1
    ).astype(np.uint8)
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    for _ in range(110):
        left, top = int(rng.integers(width - 30)), int(rng.integers(height - 30))
        color = tuple(int(c) for c in rng.integers(20, 235, 3))
        draw.rectangle(
            (left, top, left + int(rng.integers(8, 65)), top + int(rng.integers(8, 55))), fill=color
        )
    return image


@pytest.mark.parametrize("native_detail", [False, True])
def test_complete_json_contract_and_no_mutation(native_detail):
    image = detailed_image()
    before = image.tobytes(), image.size, image.mode, image.info.copy()
    result = analyze(image, native_detail=native_detail)
    assert set(result) == {
        "width",
        "height",
        "sharpness",
        "focus_measurable",
        "blur",
        "overexposed",
        "underexposed",
        "highlight_ratio",
        "shadow_ratio",
        "mean_luma",
        "confidence",
        "phash",
        "dhash",
        "histogram",
        "luma_histogram",
    }
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert (result["width"], result["height"]) == image.size
    assert type(result["sharpness"]) is float and math.isfinite(result["sharpness"])
    assert result["focus_measurable"] is True
    assert result["sharpness"] >= 0
    assert all(type(result[key]) is bool for key in ("blur", "overexposed", "underexposed"))
    assert all(0 <= result[key] <= 1 for key in ("highlight_ratio", "shadow_ratio"))
    assert 0 <= result["mean_luma"] <= 255
    assert all(re.fullmatch("[0-9a-f]{16}", result[key]) for key in ("phash", "dhash"))
    assert len(result["histogram"]) == 48
    assert all(type(value) is float and value >= 0 for value in result["histogram"])
    assert sum(result["histogram"]) == pytest.approx(1)
    assert len(result["luma_histogram"]) == 256
    assert all(type(value) is int and value >= 0 for value in result["luma_histogram"])
    assert sum(result["luma_histogram"]) == image.width * image.height
    assert "启发式" in result["confidence"] and "不能确认实际对焦" in result["confidence"]
    assert ("原尺寸像素局部采样" if native_detail else "缩放预览尺度") in result["confidence"]
    assert (image.tobytes(), image.size, image.mode, image.info) == before


def test_blurred_edges_score_lower_and_flag_blur():
    image = detailed_image()
    sharp = analyze(image)
    blurred = analyze(image.filter(ImageFilter.GaussianBlur(4)))
    assert sharp["sharpness"] > blurred["sharpness"] * 1.6
    assert not sharp["blur"]
    assert blurred["blur"]
    assert "局部边缘较宽" in blurred["confidence"]


def test_local_detail_survives_a_blurred_background():
    image = detailed_image()
    composite = image.filter(ImageFilter.GaussianBlur(5))
    composite.paste(image.crop((0, 0, 256, 192)), (0, 0))
    assert not analyze(composite)["blur"]


@pytest.mark.parametrize("native_detail", [False, True])
@pytest.mark.parametrize("value,over,under", [(255, True, False), (0, False, True), (128, False, False)])
def test_flat_exposure_and_insufficient_focus_evidence(value, over, under, native_detail):
    result = analyze(Image.new("RGB", (256, 192), (value,) * 3), native_detail=native_detail)
    assert result["overexposed"] is over
    assert result["underexposed"] is under
    assert result["mean_luma"] == value
    assert result["highlight_ratio"] == int(over)
    assert result["shadow_ratio"] == int(under)
    assert not result["blur"]
    assert result["sharpness"] == 0
    assert "无法可靠判断清晰度" in result["confidence"]
    assert result["phash"] == result["dhash"] == "0000000000000000"


def test_clipping_ratios_count_evidence_without_scene_inference():
    pixels = np.full((100, 100, 3), 128, dtype=np.uint8)
    pixels[:30] = 255
    pixels[-25:] = 0
    result = analyze(Image.fromarray(pixels))
    assert result["highlight_ratio"] == pytest.approx(0.30)
    assert result["shadow_ratio"] == pytest.approx(0.25)
    assert result["overexposed"] and result["underexposed"]
    assert "不推断场景" in result["confidence"]


@pytest.mark.parametrize("native_detail", [False, True])
def test_smooth_and_noisy_images_do_not_claim_focus(native_detail):
    ramp = np.tile(np.arange(256, dtype=np.uint8), (256, 1))
    noise = np.random.default_rng(93).integers(0, 256, (256, 256), dtype=np.uint8)
    for pixels in (ramp, noise):
        result = analyze(Image.fromarray(pixels), native_detail=native_detail)
        assert not result["blur"]
        assert "无法可靠判断清晰度" in result["confidence"]


def test_canonical_size_is_bounded_but_original_dimensions_are_preserved():
    image = detailed_image().resize((2560, 1920), Image.Resampling.LANCZOS)
    before = image.size, image.tobytes()
    result = analyze(image)
    assert (result["width"], result["height"]) == (2560, 1920)
    assert sum(result["luma_histogram"]) == 1280 * 960
    assert (image.size, image.tobytes()) == before


@pytest.mark.parametrize("native_detail", [False, True])
def test_exif_orientation_uses_copy_and_oriented_dimensions(native_detail):
    image = detailed_image(size=(96, 64))
    image.getexif()[274] = 6
    before = image.tobytes(), image.getexif().tobytes()
    result = analyze(image, native_detail=native_detail)
    assert (result["width"], result["height"]) == (64, 96)
    assert (image.tobytes(), image.getexif().tobytes()) == before


@pytest.mark.parametrize("native_detail", [False, True])
@pytest.mark.parametrize("mode,size", [("L", (1, 1)), ("RGBA", (1, 40)), ("P", (7, 7)), ("RGB", (8, 8))])
def test_tiny_and_non_rgb_inputs(mode, size, native_detail):
    result = analyze(Image.new(mode, size), native_detail=native_detail)
    json.dumps(result, allow_nan=False)
    assert len(result["histogram"]) == 48
    assert not result["blur"]


def test_sensitivity_is_monotone_and_finite():
    image = detailed_image().filter(ImageFilter.GaussianBlur(2))
    low, high = analyze(image, 0.25), analyze(image, 4)
    assert low["sharpness"] == high["sharpness"]
    assert not low["blur"] or high["blur"]
    pixels = np.full((100, 100, 3), 128, dtype=np.uint8)
    pixels[:10] = 255
    assert not analyze(Image.fromarray(pixels), 0.25)["overexposed"]
    assert analyze(Image.fromarray(pixels), 4)["overexposed"]
    for invalid in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive and finite"):
            analyze(image, invalid)


def test_native_detail_detects_blur_hidden_by_preview_downscaling():
    tile = detailed_image(size=(320, 320)).convert("L")
    image = Image.new("L", (3840, 2560))
    for x in range(0, image.width, tile.width):
        for y in range(0, image.height, tile.height):
            image.paste(tile, (x, y))
    blurred = image.filter(ImageFilter.GaussianBlur(3.5))
    sharp_native = analyze(image, native_detail=True)
    blurred_scaled = analyze(blurred)
    blurred_native = analyze(blurred, native_detail=True)
    assert not sharp_native["blur"]
    assert not blurred_scaled["blur"]  # Preview resampling hides the native edge width.
    assert blurred_native["blur"]
    assert sharp_native["sharpness"] > 2 * blurred_native["sharpness"]
    assert blurred_scaled["sharpness"] > 1.5 * blurred_native["sharpness"]
    for key in blurred_scaled.keys() - {"blur", "sharpness", "confidence"}:
        assert blurred_native[key] == blurred_scaled[key]
    assert sum(blurred_native["luma_histogram"]) <= 1280 * 1280
    assert "未采样区域未评估" in blurred_native["confidence"]


def test_native_detail_bounds_all_opencv_buffers(monkeypatch):
    shapes = []

    def bounded(original):
        def checked(source, *args, **kwargs):
            assert max(source.shape[:2]) <= 384
            shapes.append(source.shape)
            return original(source, *args, **kwargs)

        return checked

    for name in ("GaussianBlur", "Laplacian", "Sobel", "dct"):
        monkeypatch.setattr(analysis.cv2, name, bounded(getattr(analysis.cv2, name)))
    edge_shapes = []
    original_evidence = analysis._edge_evidence

    def measured(luma):
        edge_shapes.append(luma.shape)
        return original_evidence(luma)

    monkeypatch.setattr(analysis, "_edge_evidence", measured)
    result = analyze(Image.new("RGB", (3000, 2000), "gray"), native_detail=True)
    assert len(edge_shapes) == 16
    assert set(edge_shapes) == {(384, 384)}
    assert shapes
    assert not result["blur"]
    assert "无法可靠判断清晰度" in result["confidence"]


def test_small_native_roi_keeps_original_pixels_and_rejects_noise():
    image = detailed_image(size=(192, 160))
    sharp = analyze(image, native_detail=True)
    blurred = analyze(image.filter(ImageFilter.GaussianBlur(4)), native_detail=True)
    assert not sharp["blur"] and blurred["blur"]
    noise = np.random.default_rng(28).integers(0, 256, (768, 1024), dtype=np.uint8)
    uncertain = analyze(Image.fromarray(noise), native_detail=True)
    assert not uncertain["blur"]
    assert "无法可靠判断清晰度" in uncertain["confidence"]

"""HEIC export: encoding rules, metadata, names, protection of originals, and the interface."""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("pillow_heif")

from PIL import Image, ImageChops, ImageCms, ImageStat
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from test_i18n import CHINESE, texts
from test_ui import drain, make_scene

from frameshift import app as app_module
from frameshift import heic, heic_quant, i18n
from frameshift.app import MainWindow
from frameshift.heic import SIZES, convert, export_heic_copies, new_folder, plan_outputs, tile_size
from frameshift.heic_dialog import HeicDialog
from frameshift.storage import Store

ORIENTATION, MODEL, EXIF_IFD, TAKEN = 0x0112, 0x0110, 0x8769, 0x9003
RED, GREEN, BLUE = (200, 30, 30), (30, 200, 30), (30, 30, 200)


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture(params=["system", "x265"] if heic.heic_mac else ["x265"])
def encoder(request, monkeypatch):
    if request.param == "x265":
        monkeypatch.setattr(heic, "heic_mac", None)
    return request.param


def photo(size=(1200, 800), mode="RGB"):
    """Bright at the top, dark at the bottom, so its orientation shows."""
    return Image.linear_gradient("L").rotate(180).resize(size).convert(mode)


def solid(path: Path, color) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), color).save(path)
    return path


def color_of(path: Path):
    with Image.open(path) as image:
        pixel = image.convert("RGB").getpixel((32, 32))
    return (RED, GREEN, BLUE)[pixel.index(max(pixel))]


def record(path: Path, **values) -> dict:
    return {"primary": str(path), "paths": [str(path)], "raw": None, **values}


def snapshot(folder: Path):
    return {p.relative_to(folder): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize(("size", "tile"), [
    # What Apple's encoder does with these sizes.
    ((64, 64), 0), ((1023, 1023), 0), ((1024, 512), 512), ((3000, 500), 512),
    ((4032, 3024), 512), ((4500, 3000), 512), ((4032, 4032), 1024), ((5000, 5000), 1024),
])
def test_tile_rule_matches_apple(size, tile):
    assert tile_size(size) == tile


@pytest.mark.parametrize("size", [(30000, 30000), (65000, 40000)])
def test_huge_images_stay_below_the_tile_limit(size):
    tile = tile_size(size)
    assert -(-size[0] // tile) * -(-size[1] // tile) < 1000


@pytest.mark.parametrize("size", [(600, 400), (1200, 800)])  # without and with tiles
def test_metadata_orientation_profile_and_times_are_kept(tmp_path, encoder, size):
    exif = Image.Exif()
    exif[ORIENTATION], exif[MODEL] = 6, "Camera"
    exif.get_ifd(EXIF_IFD)[TAKEN] = "2024:05:06 07:08:09"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    source, target = tmp_path / "a.jpg", tmp_path / "out" / "a.HEIC"
    photo(size).save(source, exif=exif, icc_profile=icc)
    assert convert(source, target) == "converted"
    with Image.open(target) as image:
        assert image.size == size[::-1]  # upright
        assert image.getexif()[MODEL] == "Camera"
        assert image.info.get("icc_profile")
    taken = datetime(2024, 5, 6, 7, 8, 9).timestamp()
    assert target.stat().st_mtime == pytest.approx(taken, abs=1)
    if sys.platform == "win32":
        created = getattr(target.stat(), "st_birthtime", target.stat().st_ctime)
        assert created == pytest.approx(taken, abs=1)
    assert [p.name for p in target.parent.iterdir()] == ["a.HEIC"]


def test_file_time_is_used_without_exif(tmp_path):
    source = solid(tmp_path / "a.png", RED)
    os.utime(source, (1_600_000_000, 1_600_000_000))
    convert(source, tmp_path / "a.HEIC")
    assert (tmp_path / "a.HEIC").stat().st_mtime == pytest.approx(1_600_000_000, abs=1)


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "L", "P", "1"])
def test_image_modes(tmp_path, encoder, mode):
    image = photo().convert(mode)
    if mode == "RGBA":
        image.putalpha(photo(mode="L"))
    image.save(tmp_path / "a.png")
    convert(tmp_path / "a.png", tmp_path / "a.HEIC")
    with Image.open(tmp_path / "a.HEIC") as result:
        assert result.size == (1200, 800)
        assert ("A" in result.mode) == (mode == "RGBA")


@pytest.mark.parametrize("max_size", [None, 640])
def test_sixteen_bit_grey(tmp_path, encoder, max_size):
    photo(mode="L").convert("I").point(lambda v: v * 257).convert("I;16").save(tmp_path / "a.png")
    convert(tmp_path / "a.png", tmp_path / "a.HEIC", max_size)
    with Image.open(tmp_path / "a.HEIC") as image:
        assert max(image.size) == (max_size or 1200)


@pytest.mark.parametrize(("size", "option", "expected"), [
    # What Finder's Convert Image makes of the same photos.
    ((4032, 3024), "large", (1280, 960)), ((3024, 4032), "medium", (480, 640)),
    ((6000, 1000), "large", (1280, 213)), ((6000, 1000), "medium", (640, 107)),
    ((500, 300), "large", (500, 300)),
])
def test_sizes_match_finder(tmp_path, encoder, size, option, expected):
    photo(size).save(tmp_path / "a.jpg")
    convert(tmp_path / "a.jpg", tmp_path / "a.HEIC", SIZES[option])
    with Image.open(tmp_path / "a.HEIC") as image:
        assert image.size == expected


def test_rotated_photo_is_resized_upright(tmp_path, encoder):
    exif = Image.Exif()
    exif[ORIENTATION] = 6
    photo((2000, 1000)).save(tmp_path / "a.jpg", exif=exif)
    convert(tmp_path / "a.jpg", tmp_path / "a.HEIC", 640)
    with Image.open(tmp_path / "a.HEIC") as image:
        expected = photo((640, 320)).transpose(Image.Transpose.ROTATE_270)
        assert image.size == (320, 640)
        assert max(ImageStat.Stat(ImageChops.difference(image.convert("RGB"), expected)).mean) < 3


def test_quantiser_parameters_stay_in_range():
    for image in (photo((64, 64)), photo((3000, 2000)), photo((20, 5000)), photo((9000, 7000), "L"),
                  Image.new("RGB", (1000, 1000), "red"), Image.effect_noise((800, 600), 80)):
        final, before = heic_quant.encoder_params(image), heic_quant.encoder_params(image, correct=False)
        assert 1 <= float(final["x265:crf"]) <= float(before["x265:crf"]) <= 51  # only ever raises quality
        assert 0 <= float(final["x265:aq-strength"]) <= 3


def test_truncated_file_fails_and_leaves_nothing(tmp_path):
    source = tmp_path / "a.jpg"
    photo().save(source)
    source.write_bytes(source.read_bytes()[:-2000])
    with pytest.raises(OSError):
        convert(source, tmp_path / "a.HEIC")
    assert list(tmp_path.iterdir()) == [source]


def test_an_existing_file_is_never_replaced(tmp_path):
    source = solid(tmp_path / "a.png", RED)
    (tmp_path / "a.HEIC").write_text("mine")
    with pytest.raises(FileExistsError):
        convert(source, tmp_path / "a.HEIC")
    assert (tmp_path / "a.HEIC").read_text() == "mine"


def names(*files, max_size=None):
    return [target.name for _, target in plan_outputs([(Path("s", f), Path("out")) for f in files], max_size)]


def test_output_names_never_collide():
    assert names("a.jpg", "b.png") == ["a.HEIC", "b.HEIC"]
    assert names("a.jpg", "a.png", "A.webp") == ["a.HEIC", "a (2).HEIC", "A (3).HEIC"]
    # A made-up name must not take one that another photo needs.
    assert names("a.jpg", "a.png", "a (2).jpg", "A (3).jpg") == ["a.HEIC", "a (4).HEIC", "a (2).HEIC", "A (3).HEIC"]
    assert names("a.jpg", "a.heic", "b.hif") == ["a.HEIC", "a (2).heic", "b.hif"]
    assert names("b.hif", max_size=640) == ["b.HEIC"]
    assert names("a.jpg", "a.jpg") == ["a.HEIC"]  # the same photo twice


def test_export_keeps_folders_and_originals(tmp_path):
    photos = tmp_path / "photos"
    files = [solid(photos / "a.bmp", RED), solid(photos / "a.png", GREEN), solid(photos / "sub" / "a.png", BLUE)]
    convert(files[0], photos / "old.heic")
    raw, broken = photos / "only.arw", photos / "broken.jpg"
    raw.write_bytes(b"raw")
    broken.write_text("not an image")
    before = snapshot(photos)
    steps = []
    out = tmp_path / "out"
    report = export_heic_copies([record(p) for p in (*files, photos / "old.heic", raw, broken)], photos, out,
                                progress=lambda *step: steps.append(step))
    assert snapshot(photos) == before
    copies = {p.relative_to(out).as_posix(): color_of(p) for p in out.rglob("*") if p.is_file()}
    assert copies == {"a.HEIC": RED, "a (2).HEIC": GREEN, "sub/a.HEIC": BLUE, "old.heic": RED}
    assert (out / "old.heic").read_bytes() == (photos / "old.heic").read_bytes()
    assert (report["converted"], report["copied"], report["raw"]) == (3, 1, ["only.arw"])
    assert [name for name, _ in report["failed"]] == ["broken.jpg"]
    assert report["before"] == sum(p.stat().st_size for p in files) and report["after"] > 0
    assert [step[:2] for step in steps] == [(n, 5) for n in range(1, 6)]


def test_export_refuses_the_photo_folder_and_existing_folders(tmp_path):
    photos = tmp_path / "photos"
    source = solid(photos / "a.png", RED)
    for target in (photos, photos / "out", tmp_path):
        with pytest.raises(ValueError):
            export_heic_copies([record(source)], photos, target)
    (tmp_path / "taken").mkdir()
    with pytest.raises(FileExistsError):
        export_heic_copies([record(source)], photos, tmp_path / "taken")
    assert new_folder(tmp_path, "taken") == tmp_path / "taken (2)"
    assert [p.name for p in photos.iterdir()] == ["a.png"]


def test_cancelled_export_leaves_no_folder(tmp_path):
    source = solid(tmp_path / "photos" / "a.png", RED)
    report = export_heic_copies([record(source)], source.parent, tmp_path / "out", cancelled=lambda: True)
    assert report["cancelled"] and not report["converted"]
    assert not (tmp_path / "out").exists()


def outputs(folder: Path):
    return {path.name: color_of(path) for path in folder.iterdir() if path.suffix == ".HEIC"}


def run(*arguments, code=0):
    assert heic.main([str(argument) for argument in arguments]) == code


def test_command_line_writes_next_to_the_photos(tmp_path, capsys):
    solid(tmp_path / "a.bmp", RED)
    solid(tmp_path / "a.png", GREEN)
    solid(tmp_path / "sub" / "b.png", BLUE)
    run(tmp_path)
    assert outputs(tmp_path) == {"a.HEIC": RED, "a (2).HEIC": GREEN}
    assert not outputs(tmp_path / "sub")  # only with -r
    run(tmp_path, "-r")
    assert outputs(tmp_path / "sub") == {"b.HEIC": BLUE}
    assert "成功 1，跳过 2，失败 0" in capsys.readouterr().out


def test_command_line_folder_and_size(tmp_path):
    for name, color in (("x/a.png", RED), ("y/a.png", GREEN), ("z/A.png", BLUE)):
        solid(tmp_path / "in" / name, color)
    run(tmp_path / "in", "-r", "-o", tmp_path / "out", "-j", 2)
    assert outputs(tmp_path / "out") == {"a.HEIC": RED, "a (2).HEIC": GREEN, "A (3).HEIC": BLUE}
    photo().save(tmp_path / "big.jpg")
    run(tmp_path / "big.jpg", "-s", "medium")
    with Image.open(tmp_path / "big中.HEIC") as image:
        assert max(image.size) == 640


def test_quality_gives_up_the_match_with_apple(tmp_path, monkeypatch):
    monkeypatch.setattr(heic_quant, "encoder_params", lambda *_: pytest.fail("not for a chosen quality"))
    Image.effect_noise((600, 400), 60).convert("RGB").save(tmp_path / "a.png")
    sizes = []
    for quality in (20, 90):
        run(tmp_path / "a.png", "-q", quality, "--overwrite")
        sizes.append((tmp_path / "a.HEIC").stat().st_size)
    assert sizes[0] < sizes[1]


def test_overwrite(tmp_path):
    solid(tmp_path / "a.bmp", RED)
    solid(tmp_path / "a.png", GREEN)
    solid(tmp_path / "old.png", BLUE).rename(tmp_path / "a.HEIC")
    for _ in range(2):  # a second run invents no new names
        run(tmp_path, "--overwrite")
        assert outputs(tmp_path) == {"a.HEIC": RED, "a (2).HEIC": GREEN}


def test_delete_source(tmp_path):
    first, second = solid(tmp_path / "a.bmp", RED), solid(tmp_path / "a.png", GREEN)
    solid(tmp_path / "old.png", BLUE).rename(tmp_path / "a.HEIC")
    broken = tmp_path / "broken.jpg"
    broken.write_text("not an image")
    # The same photo named twice is converted once.
    run(second, tmp_path, tmp_path / ".." / tmp_path.name, "--delete-source", code=1)
    assert first.exists() or second.exists()  # the one whose name was taken is kept
    assert broken.exists() and not (tmp_path / "broken.HEIC").exists()
    kept = [path for path in (first, second) if path.exists()]
    assert len(kept) == 1 and len(outputs(tmp_path)) == 2
    with pytest.raises(SystemExit):  # the full-size photos would be gone
        run(tmp_path, "--delete-source", "-s", "small")
    assert kept[0].exists()


def test_collecting_photos(tmp_path):
    keep = solid(tmp_path / "a.png", RED)
    solid(tmp_path / "Library.photoslibrary" / "originals" / "b.png", RED)
    solid(tmp_path / "._a.png", RED)
    (tmp_path / "c.txt").write_text("")
    said = []
    inputs = [tmp_path, tmp_path / "Library.photoslibrary", tmp_path / "c.txt", tmp_path / "none"]
    assert heic.collect_photos(inputs, warn=said.append) == [keep]
    assert len(said) == 3


def test_paths_to_one_folder_share_names(tmp_path):
    (tmp_path / "s").mkdir()
    other = tmp_path / "s" / ".." / "s"
    plan = plan_outputs([(tmp_path / "s" / "a.jpg", tmp_path / "s"), (other / "a.png", other)], mark="大")
    assert [target.name for _, target in plan] == ["a大.HEIC", "a大 (2).HEIC"]


@pytest.mark.skipif(not heic.heic_mac, reason="needs macOS's encoder")
def test_same_bytes_as_the_system_converter(tmp_path):
    photo().save(tmp_path / "a.jpg")
    subprocess.run(["sips", "-s", "format", "heic", "-s", "formatOptions", "80", str(tmp_path / "a.jpg"),
                    "--out", str(tmp_path / "sips.heic")], check=True, capture_output=True)
    convert(tmp_path / "a.jpg", tmp_path / "a.HEIC")
    assert (tmp_path / "a.HEIC").read_bytes() == (tmp_path / "sips.heic").read_bytes()


def test_finder_action_is_built_from_the_script():
    folder = Path(__file__).resolve().parents[1] / "mac"
    document = plistlib.loads((folder / "转换为 HEIC.workflow" / "Contents" / "document.wflow").read_bytes())
    script = document["actions"][0]["action"]["ActionParameters"]["COMMAND_STRING"]
    assert script == (folder / "to-heic.sh").read_text(encoding="utf-8"), "run python mac/build.py"


@pytest.fixture
def window(application, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_scene(photos / "a.jpg")
    make_scene(photos / "b.jpg", blur=3)
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    yield window
    window.close()


def test_export_from_the_window(application, window, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(app_module, "alert", lambda parent, title, text="": shown.append((title, text)))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    monkeypatch.setattr(HeicDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    window.gallery.select(window.gallery.order()[:1])
    before = snapshot(window.root)
    window.export_heic()
    assert window.busy and window.cancel_button.isEnabled()
    drain(application, window)
    assert len(list((tmp_path / "FrameShift HEIC").iterdir())) == 1  # only the selected photo
    window.gallery.select([])
    window.export_heic()
    drain(application, window)
    assert len(list((tmp_path / "FrameShift HEIC (2)").iterdir())) == 2
    assert [title for title, _ in shown] == ["HEIC 副本已导出"] * 2
    assert re.search(r"已转换 2 张，[\d.]+ MB → [\d.]+ MB", shown[1][1])
    assert snapshot(window.root) == before and not window.busy

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(window.root))
    window.export_heic()
    assert shown[-1][0] == "无法导出" and not window.busy
    assert snapshot(window.root) == before


def test_dialog_choices_and_language(window):
    first, second = window.records
    second["mark"] = "keep"
    window.gallery.select([first["id"]])
    dialog = HeicDialog(window)
    assert [len(dialog.photos.itemData(i)) for i in range(dialog.photos.count())] == [1, 2, 1, 2]
    assert dialog.records() == [first] and dialog.export.isEnabled()
    dialog.photos.setItemData(0, [record(Path("only.arw"))])
    dialog._count_raw()
    assert not dialog.export.isEnabled() and "只有 RAW" in dialog.raw_note.text()
    i18n.use("en")
    try:
        assert not {t for t in texts(HeicDialog(window)) if CHINESE.search(t)}
    finally:
        i18n.use("zh")

from __future__ import annotations

import hashlib
import os
import stat
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from frameshift import scanner
from frameshift.decoder import decode_asset, decode_standard
from frameshift.discovery import discover
from frameshift.models import Asset
from frameshift.storage import Store


def make_photo(path: Path, size=(600, 400)):
    image = Image.new("RGB", size, "#446070")
    draw = ImageDraw.Draw(image)
    for index in range(12):
        draw.rectangle(
            (index * 42, index * 17, index * 42 + 90, index * 17 + 70),
            fill=(index * 19, 200 - index * 9, 80 + index * 10),
        )
    image.save(path)


def inventory(root):
    return {
        str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    }


def test_pairing_is_local_unambiguous_and_case_insensitive(tmp_path):
    folder = tmp_path / "照片"
    folder.mkdir()
    (folder / "DSC01.ARW").write_bytes(b"raw placeholder")
    make_photo(folder / "DSC01.JPG")
    (folder / "sub").mkdir()
    make_photo(folder / "sub" / "DSC01.JPG")
    make_photo(folder / "ambiguous.JPG")
    make_photo(folder / "ambiguous.jpeg")
    (folder / "ambiguous.ARW").write_bytes(b"raw")
    assets = discover(folder)
    assert len(assets) == 5
    pairs = [a for a in assets if a.kind == "RAW＋JPEG"]
    assert len(pairs) == 1
    assert pairs[0].primary.name == "DSC01.JPG"
    assert len(discover(folder, recursive=False)) == 4


def test_readonly_scan_cache_and_annotation_roundtrip(tmp_path, monkeypatch):
    photos = tmp_path / "原图"
    photos.mkdir()
    make_photo(photos / "DSC01.JPG")
    (photos / "DSC01.ARW").write_bytes(b"not a valid RAW; JPEG-first must never decode this")
    (photos / "broken.png").write_bytes(b"broken")
    before = inventory(photos)
    database = tmp_path / "cache"
    records, errors, cancelled = scanner.scan(photos, database)
    assert len(records) == 2 and len(errors) == 1 and not cancelled
    good = next(r for r in records if not r["error"])
    assert good["source"] == "JPG"
    assert good["kind"] == "RAW＋JPEG"
    assert Path(good["thumbnail"]).is_relative_to(database)
    store = Store(database)
    store.annotate(good["id"], "keep", "眼睛清楚", ["overexposed"])
    store.close()
    original_decode = scanner.decode_asset
    seen = []

    def counted(asset, **kwargs):
        seen.append(asset.primary.name)
        return original_decode(asset, **kwargs)

    monkeypatch.setattr(scanner, "decode_asset", counted)
    repeated, _, _ = scanner.scan(photos, database)
    assert "DSC01.JPG" not in seen
    restored = next(r for r in repeated if not r["error"])
    assert (restored["mark"], restored["note"], restored["dismissed"]) == (
        "keep",
        "眼睛清楚",
        ["overexposed"],
    )
    assert inventory(photos) == before


def test_modified_jpeg_invalidates_cache(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "one.jpg")
    first, _, _ = scanner.scan(photos, tmp_path / "cache")
    Image.new("RGB", (700, 500), "white").save(photos / "one.jpg")
    second, _, _ = scanner.scan(photos, tmp_path / "cache")
    assert first[0]["pixel_digest"] != second[0]["pixel_digest"]
    assert second[0]["analysis"]["overexposed"]


def test_cancellation_preserves_completed_records(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    for number in range(4):
        make_photo(photos / f"{number}.jpg")
    cancelled = threading.Event()
    records, errors, stopped = scanner.scan(
        photos, tmp_path / "cache", cancel=cancelled, ready=lambda _: cancelled.set()
    )
    assert len(records) == 1 and not errors and stopped
    store = Store(tmp_path / "cache")
    assert len(store.records(photos)) == 1
    store.close()


def test_export_and_cache_cannot_target_source_tree(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    store = Store(tmp_path / "cache")
    store.register_root(photos)
    with pytest.raises(ValueError):
        store.assert_export_safe(photos / "sub" / "selection.csv")
    with pytest.raises(ValueError):
        store.assert_export_safe(store.directory / "library.sqlite3")
    with pytest.raises(ValueError):
        store.register_root(tmp_path)
    outside = tmp_path / "export.csv"
    store.assert_export_safe(outside)
    outside.write_text("existing")
    with pytest.raises(ValueError):
        store.assert_export_safe(outside)
    store.close()


def test_exif_orientation_without_source_changes(tmp_path):
    path = tmp_path / "portrait.jpg"
    image = Image.new("RGB", (80, 40), "red")
    exif = image.getexif()
    exif[274] = 6
    exif[272] = "SONY TEST"
    image.save(path, exif=exif)
    before = path.read_bytes()
    result = decode_standard(path)
    assert result.image.size == (40, 80)
    assert result.metadata["相机"] == "SONY TEST"
    assert path.read_bytes() == before


def test_embedded_color_profile_conversion(tmp_path):
    from PIL import ImageCms

    path = tmp_path / "profile.png"
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    image = Image.new("RGB", (80, 40), (60, 100, 120))
    image.save(path, icc_profile=profile)
    decoded = decode_standard(path)
    assert decoded.image.getpixel((0, 0)) == (60, 100, 120)


def test_jpeg_pair_does_not_require_raw_decoder(tmp_path, monkeypatch):
    from frameshift import decoder

    jpeg, raw = tmp_path / "one.jpg", tmp_path / "one.arw"
    make_photo(jpeg)
    raw.write_bytes(b"not a raw")
    monkeypatch.setattr(decoder, "rawpy", None)
    asset = Asset((jpeg, raw), jpeg, raw)
    assert decode_asset(asset).source == "JPG"
    with pytest.raises(RuntimeError, match="RAW"):
        decode_asset(asset, full=True)


def test_discovery_skips_symlink_files(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(tmp_path / "outside.jpg")
    try:
        (photos / "link.jpg").symlink_to(tmp_path / "outside.jpg")
    except OSError:
        pytest.skip("This platform does not allow unprivileged symlinks")
    assert discover(photos) == []


def _set_hidden(path: Path):
    if sys.platform == "win32":
        import ctypes

        attributes = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        assert ctypes.windll.kernel32.SetFileAttributesW(str(path), attributes | 0x2)
    elif sys.platform == "darwin":
        os.chflags(path, stat.UF_HIDDEN)
    else:
        pytest.skip("This platform has no hidden-file flag besides dot names")


def test_discovery_skips_dot_files_and_dot_folders(tmp_path):
    make_photo(tmp_path / "keep.jpg")
    make_photo(tmp_path / ".hidden.jpg")
    make_photo(tmp_path / "._keep.jpg")  # macOS AppleDouble sidecar copied to other disks
    (tmp_path / ".thumbnails").mkdir()
    make_photo(tmp_path / ".thumbnails" / "cache.jpg")
    assert [a.primary.name for a in discover(tmp_path)] == ["keep.jpg"]


def test_discovery_skips_files_and_folders_with_the_hidden_flag(tmp_path):
    make_photo(tmp_path / "keep.jpg")
    make_photo(tmp_path / "secret.jpg")
    (tmp_path / "private").mkdir()
    make_photo(tmp_path / "private" / "inside.jpg")
    _set_hidden(tmp_path / "secret.jpg")
    _set_hidden(tmp_path / "private")
    assert [a.primary.name for a in discover(tmp_path)] == ["keep.jpg"]


def test_hidden_root_chosen_by_the_user_is_still_scanned(tmp_path):
    root = tmp_path / ".photos"
    root.mkdir()
    make_photo(root / "a.jpg")
    assert [a.primary.name for a in discover(root)] == ["a.jpg"]


def test_hidden_jpeg_leaves_its_raw_unpaired(tmp_path):
    make_photo(tmp_path / "shot.jpg")
    (tmp_path / "shot.arw").write_bytes(b"raw")
    _set_hidden(tmp_path / "shot.jpg")
    assets = discover(tmp_path)
    assert [(a.primary.name, a.raw.name if a.raw else None) for a in assets] == [("shot.arw", "shot.arw")]


def test_pairing_rejects_known_metadata_mismatch(tmp_path, monkeypatch):
    from frameshift import metadata

    make_photo(tmp_path / "same.jpg")
    (tmp_path / "same.arw").write_bytes(b"raw")
    monkeypatch.setattr(
        metadata,
        "read_metadata",
        lambda path: {
            "相机": "SONY A" if path.suffix == ".jpg" else "SONY B",
            "拍摄时间": "2026:11:08 12:00:00",
        },
    )
    assert len(discover(tmp_path)) == 2


def test_sensitivity_invalidates_cached_measurements(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "one.jpg")
    first, _, _ = scanner.scan(photos, tmp_path / "cache", sensitivity=0.7)
    second, _, _ = scanner.scan(photos, tmp_path / "cache", sensitivity=1.5)
    assert first[0]["thumbnail"] != second[0]["thumbnail"]


def test_rejected_scan_creates_nothing_in_source(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "one.jpg")
    before = inventory(photos)
    with pytest.raises(ValueError):
        scanner.scan(photos, photos)
    assert inventory(photos) == before
    assert {p.name for p in photos.iterdir()} == {"one.jpg"}


def test_cached_parent_and_child_memberships_survive_restart(tmp_path):
    photos = tmp_path / "photos"
    child = photos / "child"
    child.mkdir(parents=True)
    make_photo(photos / "one.jpg")
    make_photo(child / "two.jpg")
    data = tmp_path / "data"
    scanner.scan(photos, data)
    scanner.scan(child, data)
    store = Store(data)
    assert len(store.records(photos)) == 2
    assert len(store.records(child)) == 1
    store.close()


def test_star_ratings_survive_cached_and_fresh_scans(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "one.jpg")
    records, _, _ = scanner.scan(photos, tmp_path / "data")
    identity = records[0]["id"]
    store = Store(tmp_path / "data")
    store.rate(identity, 5)
    with pytest.raises(ValueError):
        store.rate(identity, 6)
    store.close()
    repeated, _, _ = scanner.scan(photos, tmp_path / "data")
    assert repeated[0]["rating"] == 5
    make_photo(photos / "one.jpg", size=(750, 500))
    repeated, _, _ = scanner.scan(photos, tmp_path / "data")
    assert repeated[0]["rating"] == 5


def test_clean_preview_requires_evidence_even_after_dismissal():
    from frameshift.library import clean_preview, flagged

    data = dict(blur=False, overexposed=False, underexposed=False, sharpness=72)
    record = {"analysis": data}
    assert not clean_preview(record)
    data["confidence"] = "局部存在较窄边缘，未见明显模糊迹象"
    assert clean_preview(record)
    data["focus_measurable"] = False
    assert not clean_preview(record)
    data.update(focus_measurable=True, overexposed=True)
    record["dismissed"] = ["overexposed"]
    assert not flagged(record)
    assert not clean_preview(record)


def test_stored_json_with_non_finite_numbers_still_loads(tmp_path):
    from frameshift import storage

    assert storage._loads('{"a": NaN, "b": [Infinity, 1]}')["b"] == [float("inf"), 1]
    root = tmp_path / "photos"
    root.mkdir()
    store = Store(tmp_path / "data", source_root=root)
    try:
        record = {"id": "x", "primary": str(root / "a.jpg"), "analysis": {"sharpness": float("nan")}}
        store.save(root, "fingerprint", record)
        (loaded,) = store.records(root)
        assert loaded["analysis"]["sharpness"] != loaded["analysis"]["sharpness"]
    finally:
        store.close()

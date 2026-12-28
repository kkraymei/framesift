from __future__ import annotations

import hashlib
import io
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

from frameshift import rating_export
from frameshift.rating_export import export_rated_copies

XMP = b"http://ns.adobe.com/xap/1.0/\0"
RATING = "{http://ns.adobe.com/xap/1.0/}Rating"
PACKET = b"""<x:xmpmeta xmlns:x="adobe:ns:meta/"
 xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
 <rdf:RDF><rdf:Description rdf:about="" xmp:Rating="5" dc:format="image/raw">
 <dc:title><rdf:Alt><rdf:li xml:lang="x-default">Original title</rdf:li></rdf:Alt></dc:title>
 <xmp:Rating>3</xmp:Rating></rdf:Description></rdf:RDF></x:xmpmeta>"""


def record(*paths, rating=0):
    return {"paths": [str(p) for p in paths], "primary": str(paths[0]), "rating": rating}


def inventory(root):
    return {
        str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    }


def segment(marker, payload):
    return b"\xff" + bytes([marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def jpeg_bytes():
    stream = io.BytesIO()
    image = Image.new("RGB", (21, 17), (43, 127, 190))
    exif = image.getexif()
    exif[272] = "SONY TEST"
    image.save(stream, format="JPEG", exif=exif, progressive=True)
    return stream.getvalue()


def split_jpeg(data):
    """Independent test parser, retaining the complete multi-scan tail."""
    position = 2
    parts = []
    while True:
        assert data[position] == 255
        marker = data[position + 1]
        if marker == 0xDA:
            return parts, data[position:]
        end = position + 2 + int.from_bytes(data[position + 2 : position + 4], "big")
        parts.append(data[position:end])
        position = end


def assert_rating(packet, expected):
    tree = ET.fromstring(packet)
    values = [n.attrib[RATING] for n in tree.iter() if RATING in n.attrib]
    values += [n.text for n in tree.iter(RATING)]
    assert values == [str(expected)]
    return tree


@pytest.mark.parametrize("rating", [0, 4])
@pytest.mark.parametrize("existing", [False, True])
def test_jpeg_lossless_merge_and_insert(tmp_path, rating, existing):
    root = tmp_path / "source"
    root.mkdir()
    path = root / "photo.JPG"
    original = jpeg_bytes()
    extra = segment(0xFE, b"keep comment") + segment(0xE2, b"ICC_PROFILE\0keep")
    if existing:
        extra += segment(0xE1, XMP + PACKET)
    original = original[:2] + extra + original[2:]
    path.write_bytes(original)
    before = inventory(root)
    dest = tmp_path / "export"
    assert export_rated_copies([record(path, rating=rating)], root, dest) == {"files": 1, "unsupported": []}
    output = (dest / path.name).read_bytes()
    old_parts, old_tail = split_jpeg(original)
    new_parts, new_tail = split_jpeg(output)
    assert old_tail == new_tail

    def is_xmp(part):
        return part[4:].startswith(XMP)

    assert [p for p in old_parts if not is_xmp(p)] == [p for p in new_parts if not is_xmp(p)]
    packets = [p[4 + len(XMP) :] for p in new_parts if is_xmp(p)]
    assert len(packets) == 1
    tree = assert_rating(packets[0], rating)
    if existing:
        assert tree.find(".//{http://purl.org/dc/elements/1.1/}title") is not None
        assert any(n.get("{http://purl.org/dc/elements/1.1/}format") == "image/raw" for n in tree.iter())
    with Image.open(io.BytesIO(original)) as a, Image.open(io.BytesIO(output)) as b:
        assert a.tobytes() == b.tobytes()
        assert b.getexif()[272] == "SONY TEST"
    assert inventory(root) == before


def test_pair_raw_sidecar_and_jpeg_including_zero(tmp_path):
    root = tmp_path / "source"
    folder = root / "nested"
    folder.mkdir(parents=True)
    raw, jpeg = folder / "photo.ARW", folder / "photo.JPG"
    raw.write_bytes(b"raw original\0\xff")
    jpeg.write_bytes(jpeg_bytes())
    raw.with_suffix(".xmp").write_bytes(PACKET)
    before = inventory(root)
    item = record(jpeg, rating=0)
    item["raw"] = str(raw)  # Include assets supplied via optional raw as well.
    dest = tmp_path / "export"
    assert export_rated_copies([item], root, dest) == {"files": 2, "unsupported": []}
    assert (dest / "nested/photo.ARW").read_bytes() == raw.read_bytes()
    tree = assert_rating((dest / "nested/photo.xmp").read_bytes(), 0)
    assert "Original title" in "".join(tree.itertext())
    assert inventory(root) == before


@pytest.mark.parametrize("extension", ["arw", "nef", "cr3"])
def test_raw_without_sidecar(tmp_path, extension):
    root = tmp_path / "source"
    root.mkdir()
    path = root / f"one.{extension}"
    path.write_bytes(b"original")
    dest = tmp_path / "export"
    export_rated_copies([record(path, rating=2)], root, dest)
    assert_rating((dest / "one.xmp").read_bytes(), 2)
    assert (dest / path.name).read_bytes() == b"original"


def test_unsupported_and_relative_paths(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    names = ["one.dng", "two.png", "three.heic"]
    for name in names:
        (root / name).write_bytes(b"untouched")
    dest = tmp_path / "export"
    result = export_rated_copies([record(*names)], root, dest)
    assert result == {"files": 0, "unsupported": names}
    assert list(dest.iterdir()) == []


@pytest.mark.parametrize("target", ["same", "child", "parent", "existing"])
def test_destination_guards_before_creation(tmp_path, target):
    root = tmp_path / "source"
    root.mkdir()
    (root / "one.arw").write_bytes(b"original")
    dest = {"same": root, "child": root / "new/deep", "parent": tmp_path, "existing": tmp_path / "existing"}[
        target
    ]
    if target == "existing":
        dest.mkdir()
        (dest / "sentinel").write_bytes(b"keep")
    before = inventory(tmp_path)
    with pytest.raises((ValueError, FileExistsError)):
        export_rated_copies([record("one.arw")], root, dest)
    assert inventory(tmp_path) == before
    assert not (root / "new").exists()


def test_outside_asset_and_traversal_create_nothing(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    outside = tmp_path / "outside.arw"
    outside.write_bytes(b"original")
    for name in (str(outside), "../outside.arw"):
        with pytest.raises(ValueError, match="outside source root"):
            export_rated_copies([record(name)], root, tmp_path / "export")
        assert not (tmp_path / "export").exists()


@pytest.mark.parametrize("kind", ["destination", "asset", "sidecar"])
def test_symlink_guards(tmp_path, kind):
    root = tmp_path / "source"
    root.mkdir()
    raw = root / "one.arw"
    raw.write_bytes(b"original")
    outside = tmp_path / "outside.arw"
    outside.write_bytes(PACKET)
    dest = tmp_path / "export"
    link = {"destination": dest, "asset": root / "link.arw", "sidecar": root / "one.xmp"}[kind]
    try:
        link.symlink_to(root if kind == "destination" else outside, target_is_directory=kind == "destination")
    except OSError:
        pytest.skip("Symlinks unavailable")
    before = inventory(root)
    with pytest.raises(ValueError):
        export_rated_copies([record(link if kind == "asset" else raw)], root, dest)
    assert inventory(root) == before
    if kind != "destination":
        assert not dest.exists()


@pytest.mark.parametrize("names", [("one.arw", "one.nef"), ("one.ARW", "one.cr3")])
def test_sidecar_collision_preflight(tmp_path, names):
    root = tmp_path / "source"
    root.mkdir()
    for name in names:
        (root / name).write_bytes(b"raw")
    with pytest.raises(ValueError, match="collision"):
        export_rated_copies([record(*names)], root, tmp_path / "export")
    assert not (tmp_path / "export").exists()


@pytest.mark.parametrize("rating", [-1, 6, True, "3"])
def test_invalid_rating(tmp_path, rating):
    with pytest.raises(ValueError, match="Rating"):
        export_rated_copies([record("none.arw", rating=rating)], tmp_path, tmp_path.parent / "export")


@pytest.mark.parametrize(
    "payload, message",
    [
        (b"http://ns.adobe.com/xmp/extension/\0anything", "Extended XMP"),
        (XMP + b"<broken", "Invalid XMP XML"),
        (XMP + PACKET + b" " * 66000, "segment length"),
    ],
)
def test_bad_jpeg_metadata_preflight(tmp_path, payload, message):
    root = tmp_path / "source"
    root.mkdir()
    path = root / "bad.jpg"
    if len(payload) + 2 <= 65535:
        block = segment(0xE1, payload)
    else:
        block = b"\xff\xe1\xff\xff" + payload[:20]
    data = jpeg_bytes()
    path.write_bytes(data[:2] + block + data[2:])
    with pytest.raises(ValueError, match=message):
        export_rated_copies([record(path)], root, tmp_path / "export")
    assert not (tmp_path / "export").exists()


def test_oversize_xmp_after_merge(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    path = root / "large.jpg"
    # Valid input exactly fills APP1; serialization's expanded namespace prefixes
    # make the merged packet exceed the standard block limit.
    seed = PACKET.replace(b"<dc:title>", b"<dc:subject/>" * 100 + b"<dc:title>")
    packet = seed.replace(b"Original title", b"a" * (65533 - len(XMP) - len(seed) + 14))
    assert len(XMP + packet) == 65533
    data = jpeg_bytes()
    path.write_bytes(data[:2] + segment(0xE1, XMP + packet) + data[2:])
    with pytest.raises(ValueError, match="APP1 size limit"):
        export_rated_copies([record(path)], root, tmp_path / "export")
    assert not (tmp_path / "export").exists()


def test_jpegs_recomputed_during_write(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    for name in ("one.jpg", "two.jpg"):
        (root / name).write_bytes(jpeg_bytes())
    dest = tmp_path / "export"
    original = rating_export._rated_jpeg
    phases = []

    def tracked(data, rating):
        phases.append(dest.exists())
        return original(data, rating)

    monkeypatch.setattr(rating_export, "_rated_jpeg", tracked)
    export_rated_copies([record("one.jpg", "two.jpg")], root, dest)
    assert phases == [False, False, True, True]


def test_exclusive_creation_does_not_overwrite(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    (root / "one.arw").write_bytes(b"raw")
    dest = tmp_path / "export"
    original = Path.open

    def racing_open(path, mode="r", *args, **kwargs):
        if path == dest / "one.arw" and mode == "xb":
            with original(path, "wb") as stream:
                stream.write(b"concurrent file")
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", racing_open)
    with pytest.raises(FileExistsError):
        export_rated_copies([record("one.arw")], root, dest)
    assert (dest / "one.arw").read_bytes() == b"concurrent file"

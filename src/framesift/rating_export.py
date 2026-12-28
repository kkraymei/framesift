"""Export rated copies without writing to originals or recompressing JPEGs."""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from .models import JPEG_EXTENSIONS, RAW_EXTENSIONS
from .storage import inside

_XMP = "http://ns.adobe.com/xap/1.0/"
_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_STANDARD = b"http://ns.adobe.com/xap/1.0/\0"
_EXTENDED = b"http://ns.adobe.com/xmp/extension/\0"
_RATING = f"{{{_XMP}}}Rating"

ET.register_namespace("x", "adobe:ns:meta/")
ET.register_namespace("rdf", _RDF)
ET.register_namespace("xmp", _XMP)


def _rated_xml(packet: bytes | None, rating: int) -> bytes:
    if packet is None:
        root = ET.Element("{adobe:ns:meta/}xmpmeta")
        rdf = ET.SubElement(root, f"{{{_RDF}}}RDF")
    else:
        try:
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
            root = ET.fromstring(packet, parser=parser)
        except ET.ParseError as error:
            raise ValueError(f"Invalid XMP XML: {error}") from error
        rdf = next(root.iter(f"{{{_RDF}}}RDF"), None)
        if rdf is None:
            raise ValueError("Invalid XMP: missing rdf:RDF")
    for node in root.iter():
        if any(str(key).endswith("}HasExtendedXMP") for key in node.attrib):
            raise ValueError("Extended XMP is not supported")
        if isinstance(node.tag, str) and node.tag.endswith("}HasExtendedXMP"):
            raise ValueError("Extended XMP is not supported")
        node.attrib.pop(_RATING, None)
        for child in list(node):
            if child.tag == _RATING:
                node.remove(child)
    description = next(rdf.iter(f"{{{_RDF}}}Description"), None)
    if description is None:
        description = ET.SubElement(rdf, f"{{{_RDF}}}Description", {f"{{{_RDF}}}about": ""})
    description.set(_RATING, str(rating))
    return ET.tostring(root, encoding="utf-8")


def _rated_jpeg(data: bytes, rating: int) -> bytes:
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("Invalid JPEG: missing SOI")
    segments = []
    packet = None
    xmp_index = None
    position = 2
    while position < len(data):
        start = position
        if data[position] != 0xFF:
            raise ValueError("Invalid JPEG marker header")
        while position < len(data) and data[position] == 0xFF:
            position += 1
        if position >= len(data):
            raise ValueError("Truncated JPEG marker")
        marker = data[position]
        position += 1
        if marker == 0xDA:
            if position + 2 > len(data):
                raise ValueError("Truncated JPEG SOS")
            length = int.from_bytes(data[position : position + 2], "big")
            if length < 2 or position + length > len(data):
                raise ValueError("Invalid JPEG SOS length")
            tail = data[start:]
            break
        if marker in (0, 0xD8, 0xD9):
            raise ValueError("Invalid JPEG: expected header before SOS")
        if marker == 1 or 0xD0 <= marker <= 0xD7:
            segments.append(data[start:position])
            continue
        if position + 2 > len(data):
            raise ValueError("Truncated JPEG segment")
        length = int.from_bytes(data[position : position + 2], "big")
        end = position + length
        if length < 2 or end > len(data):
            raise ValueError("Invalid JPEG segment length")
        payload = data[position + 2 : end]
        if marker == 0xE1 and payload.startswith(_EXTENDED):
            raise ValueError("Extended XMP is not supported")
        if marker == 0xE1 and payload.startswith(_STANDARD):
            if xmp_index is not None:
                raise ValueError("Multiple standard XMP blocks are not supported")
            xmp_index = len(segments)
            packet = payload[len(_STANDARD) :]
        segments.append(data[start:end])
        position = end
    else:
        raise ValueError("Invalid JPEG: missing SOS")
    payload = _STANDARD + _rated_xml(packet, rating)
    if len(payload) + 2 > 65535:
        raise ValueError("Rated XMP exceeds JPEG APP1 size limit (65535 bytes)")
    block = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    if xmp_index is None:
        segments.append(block)
    else:
        # Preserve any marker fill bytes ahead of the replaced APP1 marker.
        old = segments[xmp_index]
        fill = len(old) - len(old.lstrip(b"\xff")) - 1
        segments[xmp_index] = b"\xff" * fill + block
    return b"\xff\xd8" + b"".join(segments) + tail


def _supported(path: Path) -> bool:
    suffix = path.suffix.lower()
    return suffix in RAW_EXTENSIONS - {".dng"} or suffix in JPEG_EXTENSIONS


def outline(records: list[dict]) -> dict[str, int]:
    """What an export of these photos will hold, from their names alone."""
    readable = [r for r in records if not r.get("error")]
    files = {Path(name) for r in readable for name in r["paths"]}
    return {
        "photos": sum(any(_supported(Path(name)) for name in r["paths"]) for r in readable),
        "files": sum(map(_supported, files)),
        "unsupported": sum(not _supported(path) for path in files),
        "unreadable": len(records) - len(readable),
    }


def export_rated_copies(records: list[dict], source_root: Path, destination: Path) -> dict:
    """Return copied asset count and skipped names; sidecars do not count as assets.

    Invalid paths, collisions, or unsupported JPEG metadata raise ValueError before
    destination creation. The caller also guards historical roots via Store.
    """
    root = Path(source_root).resolve(strict=True)
    dest = Path(destination).resolve()
    if not root.is_dir():
        raise ValueError("Source root must be a directory")
    if inside(dest, root) or inside(root, dest):
        raise ValueError("Source and destination must not overlap (ancestor relation)")
    if Path(destination).exists() or Path(destination).is_symlink() or dest.exists():
        raise FileExistsError(f"Destination already exists: {destination}")

    assets: dict[Path, int] = {}
    for record in records:
        rating = record["rating"]
        if type(rating) is not int or not 0 <= rating <= 5:
            raise ValueError("Rating must be an integer from 0 to 5")
        names = list(record["paths"])
        names.extend(record[key] for key in ("raw", "primary") if record.get(key))
        for name in names:
            path = Path(name)
            path = (root / path).resolve(strict=True) if not path.is_absolute() else path.resolve(strict=True)
            if not path.is_relative_to(root):
                raise ValueError(f"Asset is outside source root: {name}")
            if not path.is_file():
                raise ValueError(f"Asset is not a file: {name}")
            if path in assets and assets[path] != rating:
                raise ValueError(f"Conflicting ratings for {name}")
            assets[path] = rating

    outputs: dict[Path, bytes | Path | tuple[Path, int]] = {}
    output_names: set[str] = set()
    output_parents: set[str] = set()
    unsupported = []
    count = 0

    def reserve(relative: Path, content: bytes | Path | tuple[Path, int]) -> None:
        key = relative.as_posix().casefold()
        parents = {p.as_posix().casefold() for p in relative.parents if p != Path(".")}
        if key in output_names or key in output_parents or parents & output_names:
            raise ValueError(f"Output collision: {relative}")
        output_names.add(key)
        output_parents.update(parents)
        outputs[relative] = content

    for path, rating in assets.items():
        relative = path.relative_to(root)
        suffix = path.suffix.lower()
        if suffix in RAW_EXTENSIONS - {".dng"}:
            reserve(relative, path)
            sidecar = path.with_suffix(".xmp")
            resolved_sidecar = sidecar.resolve()
            if not resolved_sidecar.is_relative_to(root):
                raise ValueError(f"Sidecar is outside source root: {sidecar}")
            packet = sidecar.read_bytes() if sidecar.exists() else None
            reserve(relative.with_suffix(".xmp"), _rated_xml(packet, rating))
        elif suffix in JPEG_EXTENSIONS:
            try:
                _rated_jpeg(path.read_bytes(), rating)
            except ValueError as error:
                raise ValueError(f"{relative}: {error}") from error
            reserve(relative, (path, rating))
        else:
            unsupported.append(str(relative))
            continue
        count += 1

    dest.mkdir(parents=True, exist_ok=False)
    for relative, content in outputs.items():
        output = dest / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, tuple):
            content = _rated_jpeg(content[0].read_bytes(), content[1])
        with output.open("xb") as stream:
            if isinstance(content, Path):
                with content.open("rb") as original:
                    shutil.copyfileobj(original, stream)
            else:
                stream.write(content)
    return {"files": count, "unsupported": unsupported}

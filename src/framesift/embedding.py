"""Whole-image DINOv2-small features that let similar grouping follow photo content.

Global hashes and colour histograms are dominated by large plain areas (sky, night,
studio backdrops), so bursts of a small subject look unrelated while different
subjects on the same background look alike. A self-supervised ViT feature describes
what is in the frame instead. Stored per record as
``{"version": VERSION, "vector": <base64 float16>}``; a missing model or runtime simply
leaves records without features and grouping falls back to the hash measurements.
"""

from __future__ import annotations

import base64
import threading
from pathlib import Path

import numpy as np
from PIL import Image

VERSION = "dinov2s-224-1"
SIZE = 224
DIMENSIONS = 384
MODEL = Path(__file__).parent / "resources" / "models" / "embed.onnx"
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def available(model: Path = MODEL) -> bool:
    if not model.is_file():
        return False
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


class Embedder:
    """One ONNX Runtime session; ``run`` is thread-safe, so scan workers share it."""

    def __init__(self, model: Path = MODEL):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # threads wait idle
        options.enable_cpu_mem_arena = False  # it would keep the memory of every parallel run
        options.log_severity_level = 3
        self.session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])

    def vector(self, image: Image.Image) -> np.ndarray:
        """Unit-length CLS feature of the whole frame, squeezed to 224x224 (aspect is not kept)."""
        rgb = image.convert("RGB").resize((SIZE, SIZE), Image.Resampling.BICUBIC, reducing_gap=2.0)
        pixels = ((np.asarray(rgb, dtype=np.float32) / 255 - _MEAN) / _STD).transpose(2, 0, 1)[None]
        cls = self.session.run(["cls"], {"pixels": np.ascontiguousarray(pixels)})[0][0]
        norm = float(np.linalg.norm(cls))
        if cls.shape != (DIMENSIONS,) or not np.isfinite(norm) or norm == 0:
            raise ValueError("invalid image feature")
        return (cls / norm).astype(np.float32)

    def embed(self, image: Image.Image) -> dict:
        return encode(self.vector(image))


def encode(vector: np.ndarray) -> dict:
    data = np.asarray(vector, dtype="<f2").tobytes()
    return {"version": VERSION, "vector": base64.b64encode(data).decode("ascii")}


def decode(value: object) -> np.ndarray | None:
    """The stored unit vector, or None when absent, from another model version, or malformed."""
    if not isinstance(value, dict) or value.get("version") != VERSION:
        return None
    try:
        raw = base64.b64decode(value["vector"], validate=True)
    except (KeyError, TypeError, ValueError):
        return None
    if len(raw) != DIMENSIONS * 2:
        return None
    vector = np.frombuffer(raw, dtype="<f2").astype(np.float32)
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm == 0:
        return None
    return vector / norm


def current(record: dict) -> bool:
    return decode(record.get("embedding")) is not None


_lock = threading.Lock()
_shared: dict[Path, Embedder] = {}


def shared(model: Path = MODEL) -> Embedder:
    with _lock:
        embedder = _shared.get(model)
        if embedder is None:
            embedder = _shared[model] = Embedder(model)
        return embedder

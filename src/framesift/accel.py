"""Optional hardware acceleration for the local detection and pose models.

Only Apple's Core ML provider (Metal GPU) is used for now, because the regular
``onnxruntime`` wheel for macOS already contains it; other systems keep the CPU.
The ML Program format is required: the older NeuralNetwork format computes in half
precision and moved boxes by more than ten pixels on the 640 px model input.

The CPU session always exists as well. The accelerated one must first reproduce its
output, and any later failure falls back to it for good, so acceleration can change
speed but never whether or how a photo is recognised.
"""

from __future__ import annotations

import logging

import numpy as np

_log = logging.getLogger(__name__)
_COREML = (
    "CoreMLExecutionProvider",
    {"ModelFormat": "MLProgram", "MLComputeUnits": "CPUAndGPU", "RequireStaticInputShapes": "1"},
)
# Largest accepted difference from the CPU output, in model-input pixels (scores are 0..1).
_TOLERANCE = 0.1

_enabled = True


def set_enabled(value: bool) -> None:
    """Applies to sessions created afterwards."""
    global _enabled
    _enabled = bool(value)


def enabled() -> bool:
    return _enabled


def available() -> bool:
    try:
        import onnxruntime as ort
    except ImportError:
        return False
    return _COREML[0] in getattr(ort, "get_available_providers", list)()


class Session:
    """Accelerated session with a permanent fallback to the equivalent CPU session."""

    def __init__(self, fast, cpu):
        self._fast = fast
        self._cpu = cpu

    @property
    def accelerated(self) -> bool:
        return self._fast is not None

    def get_inputs(self):
        return self._cpu.get_inputs()

    def get_outputs(self):
        return self._cpu.get_outputs()

    def run(self, names, feeds):
        fast = self._fast
        if fast is not None:
            try:
                return fast.run(names, feeds)
            except Exception as exc:
                self._fast = None
                _log.warning("Hardware acceleration stopped, continuing on the CPU: %s", exc)
        return self._cpu.run(names, feeds)


def wrap(ort, path: str, options, cpu, shape: tuple[int, ...]):
    """``cpu`` itself, or a :class:`Session` around it when the accelerator agrees with it."""
    if not _enabled or not available():
        return cpu
    try:
        fast = ort.InferenceSession(path, sess_options=options, providers=[_COREML, "CPUExecutionProvider"])
        if _COREML[0] not in fast.get_providers():
            return cpu
        probe = {cpu.get_inputs()[0].name: np.random.default_rng(0).random(shape, dtype=np.float32)}
        for wanted, got in zip(cpu.run(None, probe), fast.run(None, probe), strict=True):
            if wanted.shape != got.shape or not np.allclose(wanted, got, rtol=0, atol=_TOLERANCE):
                raise RuntimeError("its output differs from the CPU")
    except Exception as exc:
        _log.warning("Hardware acceleration is not used: %s", exc)
        return cpu
    return Session(fast, cpu)

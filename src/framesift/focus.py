"""Preview focus peaking, not camera AF-point or subject-focus inference."""

import cv2
import numpy as np


def focus_mask(rgb: np.ndarray, sensitivity: float = 1.0) -> np.ndarray:
    """Highlight narrow, high-contrast edges; weak texture remains unmarked."""
    gray = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2GRAY).astype(np.float32)
    smooth = cv2.GaussianBlur(gray, (0, 0), 0.7)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.125)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.125)
    gradient = np.hypot(gx, gy)
    curvature = np.abs(cv2.Laplacian(smooth, cv2.CV_32F))
    noise = float(np.median(np.abs(cv2.Laplacian(gray, cv2.CV_32F)))) / 3.02
    return (
        (gradient > max(12.0 / sensitivity, noise * 3))
        & (curvature > 8.0 / sensitivity)
        & (curvature > gradient * (0.35 / sensitivity))
    )

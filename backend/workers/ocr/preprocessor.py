import cv2
import numpy as np


def _to_grayscale(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _upscale_if_needed(gray: np.ndarray, min_long_side: int = 1200, max_scale: float = 8.0) -> np.ndarray:
    height, width = gray.shape[:2]
    long_side = max(height, width)
    if long_side <= 0 or long_side >= min_long_side:
        return gray
    scale = min(max_scale, min_long_side / float(long_side))
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    return cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_CUBIC)


def _denoise(gray: np.ndarray) -> np.ndarray:
    return cv2.fastNlMeansDenoising(gray, None, h=10, templateWindowSize=7, searchWindowSize=21)


def _deskew(gray: np.ndarray) -> np.ndarray:
    """Estimate small skew angle from foreground pixels and rotate upright if within +-15 deg."""
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thresh = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 50:
        return gray

    # Note: np.where returns (row=y, col=x); swap to (x, y) for minAreaRect
    points = coords[:, ::-1].astype(np.float32)
    angle = cv2.minAreaRect(points)[-1]
    if angle < -45.0:
        angle = 90.0 + angle
    elif angle > 45.0:
        angle = angle - 90.0

    # Ignore negligible jitter (< 0.5 deg) or extreme angles (> 15 deg) likely from layout shapes
    if abs(angle) < 0.5 or abs(angle) > 15.0:
        return gray

    height, width = gray.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(
        gray,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _binarize(gray: np.ndarray) -> np.ndarray:
    return cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        11,
    )


def preprocess_image(image: np.ndarray, min_long_side: int = 1200) -> np.ndarray:
    """
    Full OCR preprocessing pipeline:
    grayscale -> upscale (if low-res) -> denoise -> deskew -> adaptive threshold.
    """
    if image is None or image.size == 0:
        raise ValueError("Empty image array provided for preprocessing")

    gray = _to_grayscale(image)
    upscaled = _upscale_if_needed(gray, min_long_side=min_long_side)
    denoised = _denoise(upscaled)
    deskewed = _deskew(denoised)
    return _binarize(deskewed)

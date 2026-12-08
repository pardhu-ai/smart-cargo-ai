"""In-memory image preparation helpers for carton calibration workflows."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Real

import numpy as np


@dataclass(frozen=True)
class CropCoordinates:
    """Integer crop bounds in original-image coordinates, with exclusive x2/y2."""

    x1: int
    y1: int
    x2: int
    y2: int


def crop_carton_image(
    image: np.ndarray,
    bounding_box: Mapping[str, object] | object,
    *,
    expected_image_width: int,
    expected_image_height: int,
) -> tuple[np.ndarray, CropCoordinates]:
    """Validate source dimensions, clip a YOLO box, and return its image crop."""
    if not isinstance(image, np.ndarray) or image.ndim < 2:
        raise ValueError("Image must be a decoded NumPy array")

    image_height, image_width = image.shape[:2]
    if image_width <= 0 or image_height <= 0:
        raise ValueError("Image must have positive dimensions")
    if image_width != expected_image_width or image_height != expected_image_height:
        raise ValueError("Uploaded image dimensions do not match the inventory source image")

    coordinates = {
        name: _coordinate_value(bounding_box, name)
        for name in ("x1", "y1", "x2", "y2")
    }
    if coordinates["x1"] >= coordinates["x2"] or coordinates["y1"] >= coordinates["y2"]:
        raise ValueError("Bounding box must have positive width and height")

    x1 = max(0, min(image_width, math.floor(coordinates["x1"])))
    y1 = max(0, min(image_height, math.floor(coordinates["y1"])))
    x2 = max(0, min(image_width, math.ceil(coordinates["x2"])))
    y2 = max(0, min(image_height, math.ceil(coordinates["y2"])))
    if x2 <= x1 or y2 <= y1:
        raise ValueError("Bounding box does not overlap the uploaded image")

    crop = image[y1:y2, x1:x2].copy()
    if crop.size == 0 or crop.shape[0] == 0 or crop.shape[1] == 0:
        raise ValueError("Bounding box produced an empty image crop")

    return crop, CropCoordinates(x1=x1, y1=y1, x2=x2, y2=y2)


def _coordinate_value(bounding_box: Mapping[str, object] | object, name: str) -> float:
    try:
        raw_value = bounding_box[name] if isinstance(bounding_box, Mapping) else getattr(bounding_box, name)
    except (KeyError, AttributeError, TypeError) as error:
        raise ValueError(f"Bounding box is missing coordinate {name}") from error

    if isinstance(raw_value, bool) or not isinstance(raw_value, Real):
        raise ValueError(f"Bounding box coordinate {name} must be a finite number")
    value = float(raw_value)
    if not math.isfinite(value):
        raise ValueError(f"Bounding box coordinate {name} must be a finite number")
    return value

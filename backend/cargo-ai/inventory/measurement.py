"""Planar, reference-based physical face measurement helpers.

These estimates are valid only when the reference and measured face lie on the
same physical plane. The caller's coplanarity declaration cannot prove that.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np
from pydantic import ValidationError

from inventory.schemas import CalibrationReference, ImagePoint

MIN_QUADRILATERAL_AREA_PX = 4.0


@dataclass(frozen=True)
class PlanarMeasurementResult:
    """Structured output; absent measurements are always represented by None."""

    status: Literal["estimated", "insufficient_information"]
    face_width_cm: float | None
    face_height_cm: float | None
    third_dimension_cm: None
    third_dimension_status: Literal["unresolved"]
    is_estimate: bool
    reason_code: str | None
    uncertainty: str


def estimate_planar_face_dimensions(
    image: np.ndarray,
    reference: CalibrationReference | Mapping[str, object],
    carton_face_corners_px: Sequence[ImagePoint | Mapping[str, object] | Sequence[float]],
    *,
    coplanar_with_reference: bool | None,
) -> PlanarMeasurementResult:
    """Estimate two carton-face dimensions from a coplanar known-size reference.

    The four points for both quadrilaterals must be ordered clockwise in image
    coordinates (top-left, top-right, bottom-right, bottom-left). No third
    carton dimension is inferred from a single face.
    """
    if not isinstance(image, np.ndarray) or image.ndim < 2:
        return _insufficient("invalid_image")
    image_height, image_width = image.shape[:2]
    if image_width <= 0 or image_height <= 0:
        return _insufficient("invalid_image")

    if coplanar_with_reference is not True:
        return _insufficient("coplanarity_not_declared")

    try:
        calibration = (
            reference
            if isinstance(reference, CalibrationReference)
            else CalibrationReference.model_validate(reference)
        )
        calibration.validate_image_bounds(image_width, image_height)
        carton_points = _validated_points(carton_face_corners_px)
        _validate_clockwise_convex_quad(carton_points)
        _validate_image_bounds(carton_points, image_width, image_height)
        reference_points_for_validation = [
            (point.x, point.y) for point in calibration.corners_px
        ]
        _validate_clockwise_convex_quad(reference_points_for_validation)
        _validate_image_bounds(reference_points_for_validation, image_width, image_height)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return _insufficient("invalid_geometry")

    reference_points = np.asarray(
        [(point.x, point.y) for point in calibration.corners_px], dtype=np.float32
    )
    physical_reference = np.asarray(
        [
            (0.0, 0.0),
            (calibration.reference_width_cm, 0.0),
            (calibration.reference_width_cm, calibration.reference_height_cm),
            (0.0, calibration.reference_height_cm),
        ],
        dtype=np.float32,
    )

    try:
        homography = cv2.getPerspectiveTransform(reference_points, physical_reference)
        if not np.isfinite(homography).all() or abs(float(np.linalg.det(homography))) < 1e-12:
            return _insufficient("invalid_reference_geometry")
        carton_array = np.asarray(carton_points, dtype=np.float32).reshape(1, 4, 2)
        mapped = cv2.perspectiveTransform(carton_array, homography).reshape(4, 2)
    except cv2.error:
        return _insufficient("homography_failed")

    if not np.isfinite(mapped).all():
        return _insufficient("homography_failed")
    try:
        _validate_clockwise_convex_quad([tuple(point) for point in mapped])
    except ValueError:
        return _insufficient("invalid_mapped_carton_geometry")

    # Average opposing sides to reduce small corner-picking asymmetries.
    width_cm = (_distance(mapped[0], mapped[1]) + _distance(mapped[3], mapped[2])) / 2
    height_cm = (_distance(mapped[0], mapped[3]) + _distance(mapped[1], mapped[2])) / 2
    rounded_width = round(float(width_cm), 1)
    rounded_height = round(float(height_cm), 1)
    if not np.isfinite((width_cm, height_cm)).all() or rounded_width <= 0 or rounded_height <= 0:
        return _insufficient("invalid_measurement_geometry")

    return PlanarMeasurementResult(
        status="estimated",
        face_width_cm=rounded_width,
        face_height_cm=rounded_height,
        third_dimension_cm=None,
        third_dimension_status="unresolved",
        is_estimate=True,
        reason_code=None,
        uncertainty=_UNCERTAINTY,
    )


_UNCERTAINTY = (
    "Estimate assumes the reference and carton face are coplanar. This cannot be "
    "verified from the image alone; corner selection, perspective, and lens distortion "
    "can affect accuracy. The third carton dimension is unresolved."
)


def _insufficient(reason_code: str) -> PlanarMeasurementResult:
    return PlanarMeasurementResult(
        status="insufficient_information",
        face_width_cm=None,
        face_height_cm=None,
        third_dimension_cm=None,
        third_dimension_status="unresolved",
        is_estimate=False,
        reason_code=reason_code,
        uncertainty=_UNCERTAINTY,
    )


def _validated_points(
    raw_points: Sequence[ImagePoint | Mapping[str, object] | Sequence[float]],
) -> list[tuple[float, float]]:
    if isinstance(raw_points, (str, bytes)) or len(raw_points) != 4:
        raise ValueError("Exactly four carton face corners are required")
    points: list[tuple[float, float]] = []
    for raw_point in raw_points:
        if isinstance(raw_point, Mapping):
            point = ImagePoint.model_validate(raw_point)
        elif isinstance(raw_point, ImagePoint):
            point = raw_point
        elif isinstance(raw_point, Sequence) and len(raw_point) == 2:
            point = ImagePoint.model_validate({"x": raw_point[0], "y": raw_point[1]})
        else:
            raise ValueError("Carton face corners must be coordinate pairs")
        points.append((float(point.x), float(point.y)))
    return points


def _validate_image_bounds(
    points: Sequence[tuple[float, float]], image_width: int, image_height: int
) -> None:
    if any(x < 0 or y < 0 or x > image_width - 1 or y > image_height - 1 for x, y in points):
        raise ValueError("Corner lies outside the decoded image")


def _validate_clockwise_convex_quad(points: Sequence[tuple[float, float]]) -> None:
    if len(points) != 4 or not np.isfinite(np.asarray(points, dtype=np.float64)).all():
        raise ValueError("Four finite points are required")
    crosses = []
    for index in range(4):
        first = np.asarray(points[index], dtype=np.float64)
        second = np.asarray(points[(index + 1) % 4], dtype=np.float64)
        third = np.asarray(points[(index + 2) % 4], dtype=np.float64)
        edge_a = second - first
        edge_b = third - second
        crosses.append(float(edge_a[0] * edge_b[1] - edge_a[1] * edge_b[0]))
    area = abs(float(cv2.contourArea(np.asarray(points, dtype=np.float32))))
    if any(cross <= 0 for cross in crosses) or area < MIN_QUADRILATERAL_AREA_PX:
        raise ValueError("Corners must form a non-degenerate clockwise convex quadrilateral")


def _distance(first: np.ndarray, second: np.ndarray) -> float:
    return float(np.linalg.norm(np.asarray(first, dtype=np.float64) - np.asarray(second, dtype=np.float64)))

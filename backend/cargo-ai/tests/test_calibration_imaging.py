"""Tests for safe carton cropping and calibration input validation."""

import unittest

import numpy as np
from pydantic import ValidationError

from inventory.imaging import CropCoordinates, crop_carton_image
from inventory.schemas import CalibrationReference


def reference_payload(**updates: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "reference_width_cm": 10,
        "reference_height_cm": 8,
        "corners_px": [
            {"x": 20, "y": 20},
            {"x": 60, "y": 20},
            {"x": 60, "y": 52},
            {"x": 20, "y": 52},
        ],
        "coplanar_with_carton_face": True,
    }
    payload.update(updates)
    return payload


class CartonCropTests(unittest.TestCase):
    def setUp(self) -> None:
        self.image = np.arange(100 * 120 * 3, dtype=np.uint8).reshape(100, 120, 3)

    def crop(self, box: dict[str, object]):
        return crop_carton_image(
            self.image,
            box,
            expected_image_width=120,
            expected_image_height=100,
        )

    def test_valid_carton_crop_returns_image_and_original_coordinates(self) -> None:
        crop, coordinates = self.crop({"x1": 10, "y1": 20, "x2": 40, "y2": 60})

        self.assertEqual(crop.shape, (40, 30, 3))
        self.assertEqual(coordinates, CropCoordinates(10, 20, 40, 60))
        np.testing.assert_array_equal(crop, self.image[20:60, 10:40])

    def test_fractional_coordinates_expand_outward_to_cover_box(self) -> None:
        crop, coordinates = self.crop({"x1": 10.2, "y1": 20.7, "x2": 40.1, "y2": 60.01})

        self.assertEqual(coordinates, CropCoordinates(10, 20, 41, 61))
        self.assertEqual(crop.shape, (41, 31, 3))

    def test_partially_outside_box_is_clipped_to_image(self) -> None:
        crop, coordinates = self.crop({"x1": -5, "y1": 10, "x2": 30, "y2": 120})

        self.assertEqual(coordinates, CropCoordinates(0, 10, 30, 100))
        self.assertEqual(crop.shape, (90, 30, 3))

    def test_empty_or_degenerate_boxes_are_rejected(self) -> None:
        boxes = (
            {"x1": 10, "y1": 10, "x2": 10, "y2": 20},
            {"x1": 10, "y1": 20, "x2": 20, "y2": 20},
            {"x1": 130, "y1": 10, "x2": 150, "y2": 20},
            {"x1": 10, "y1": 120, "x2": 20, "y2": 140},
        )
        for box in boxes:
            with self.subTest(box=box), self.assertRaises(ValueError):
                self.crop(box)

    def test_non_finite_box_coordinates_are_rejected(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.crop({"x1": value, "y1": 1, "x2": 10, "y2": 12})

    def test_source_image_dimensions_must_match_inventory(self) -> None:
        with self.assertRaisesRegex(ValueError, "do not match"):
            crop_carton_image(
                self.image,
                {"x1": 1, "y1": 1, "x2": 10, "y2": 10},
                expected_image_width=121,
                expected_image_height=100,
            )


class CalibrationReferenceTests(unittest.TestCase):
    def test_valid_planar_reference_and_image_bounds(self) -> None:
        reference = CalibrationReference.model_validate(reference_payload())
        reference.validate_image_bounds(image_width=120, image_height=100)

        self.assertEqual(reference.reference_width_cm, 10)
        self.assertEqual(reference.reference_height_cm, 8)
        self.assertTrue(reference.coplanar_with_carton_face)

    def test_invalid_reference_dimensions_are_rejected(self) -> None:
        for field, value in (
            ("reference_width_cm", 0),
            ("reference_width_cm", -1),
            ("reference_height_cm", 0),
            ("reference_height_cm", 1000.01),
            ("reference_width_cm", float("nan")),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                CalibrationReference.model_validate(reference_payload(**{field: value}))

    def test_corner_count_and_clockwise_order_are_required(self) -> None:
        with self.assertRaises(ValidationError):
            CalibrationReference.model_validate(reference_payload(corners_px=[{"x": 1, "y": 1}] * 3))

        counter_clockwise = [
            {"x": 20, "y": 20},
            {"x": 20, "y": 52},
            {"x": 60, "y": 52},
            {"x": 60, "y": 20},
        ]
        with self.assertRaises(ValidationError):
            CalibrationReference.model_validate(reference_payload(corners_px=counter_clockwise))

    def test_out_of_image_reference_points_are_rejected(self) -> None:
        reference = CalibrationReference.model_validate(
            reference_payload(
                corners_px=[
                    {"x": 20, "y": 20},
                    {"x": 130, "y": 20},
                    {"x": 130, "y": 52},
                    {"x": 20, "y": 52},
                ]
            )
        )
        with self.assertRaisesRegex(ValueError, "within the uploaded image"):
            reference.validate_image_bounds(image_width=120, image_height=100)

    def test_degenerate_reference_geometry_is_rejected(self) -> None:
        for corners in (
            [{"x": 20, "y": 20}] * 4,
            [
                {"x": 10, "y": 20},
                {"x": 20, "y": 20},
                {"x": 30, "y": 20},
                {"x": 40, "y": 20},
            ],
            [
                {"x": 20, "y": 20},
                {"x": 60, "y": 20},
                {"x": 30, "y": 30},
                {"x": 20, "y": 52},
            ],
        ):
            with self.subTest(corners=corners), self.assertRaises(ValidationError):
                CalibrationReference.model_validate(reference_payload(corners_px=corners))

    def test_coplanarity_must_be_explicitly_true(self) -> None:
        with self.assertRaises(ValidationError):
            CalibrationReference.model_validate(
                reference_payload(coplanar_with_carton_face=False)
            )


if __name__ == "__main__":
    unittest.main()

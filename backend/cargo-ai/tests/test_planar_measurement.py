"""Synthetic tests for the reference-based planar measurement engine."""

import unittest

import cv2
import numpy as np

from inventory.measurement import estimate_planar_face_dimensions
from inventory.schemas import CalibrationReference


def make_reference(corners=None, **updates):
    payload = {
        "reference_width_cm": 10.0,
        "reference_height_cm": 8.0,
        "corners_px": corners or [
            {"x": 50, "y": 50},
            {"x": 150, "y": 50},
            {"x": 150, "y": 130},
            {"x": 50, "y": 130},
        ],
        "coplanar_with_carton_face": True,
    }
    payload.update(updates)
    return CalibrationReference.model_validate(payload)


class PlanarMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((400, 500, 3), dtype=np.uint8)

    def estimate(self, reference, carton_corners, *, coplanar=True):
        return estimate_planar_face_dimensions(
            self.image,
            reference,
            carton_corners,
            coplanar_with_reference=coplanar,
        )

    def test_front_facing_synthetic_geometry_returns_known_dimensions(self):
        result = self.estimate(
            make_reference(),
            [(200, 50), (300, 50), (300, 130), (200, 130)],
        )

        self.assertEqual(result.status, "estimated")
        self.assertEqual(result.face_width_cm, 10.0)
        self.assertEqual(result.face_height_cm, 8.0)
        self.assertTrue(result.is_estimate)

    def test_perspective_distorted_plane_returns_known_dimensions(self):
        ref_pixels = np.asarray(
            [(80, 60), (260, 80), (240, 230), (60, 210)], dtype=np.float32
        )
        world_reference = np.asarray(
            [(0, 0), (10, 0), (10, 8), (0, 8)], dtype=np.float32
        )
        world_to_image = cv2.getPerspectiveTransform(world_reference, ref_pixels)
        carton_world = np.asarray(
            [(12, 1), (22, 1), (22, 7), (12, 7)], dtype=np.float32
        ).reshape(1, 4, 2)
        carton_pixels = cv2.perspectiveTransform(carton_world, world_to_image).reshape(4, 2)
        reference = make_reference(
            corners=[{"x": float(x), "y": float(y)} for x, y in ref_pixels]
        )

        result = self.estimate(reference, [tuple(point) for point in carton_pixels])

        self.assertEqual(result.status, "estimated")
        self.assertAlmostEqual(result.face_width_cm, 10.0, delta=0.1)
        self.assertAlmostEqual(result.face_height_cm, 6.0, delta=0.1)

    def test_invalid_carton_point_ordering_returns_insufficient_information(self):
        result = self.estimate(
            make_reference(),
            [(200, 50), (200, 130), (300, 130), (300, 50)],
        )
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_degenerate_reference_geometry_returns_insufficient_information(self):
        bad_reference = {
            "reference_width_cm": 10,
            "reference_height_cm": 8,
            "corners_px": [{"x": 50, "y": 50}] * 4,
            "coplanar_with_carton_face": True,
        }
        result = self.estimate(
            bad_reference, [(200, 50), (300, 50), (300, 130), (200, 130)]
        )
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_degenerate_carton_geometry_returns_insufficient_information(self):
        result = self.estimate(
            make_reference(),
            [(200, 50), (250, 50), (300, 50), (350, 50)],
        )
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_non_finite_carton_coordinates_return_insufficient_information(self):
        result = self.estimate(
            make_reference(),
            [(200, 50), (float("nan"), 50), (300, 130), (200, 130)],
        )
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_out_of_image_coordinates_return_insufficient_information(self):
        result = self.estimate(
            make_reference(),
            [(450, 50), (501, 50), (501, 130), (450, 130)],
        )
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_reference_and_carton_must_be_declared_coplanar(self):
        carton = [(200, 50), (300, 50), (300, 130), (200, 130)]
        false_result = self.estimate(make_reference(), carton, coplanar=False)
        missing_result = self.estimate(make_reference(), carton, coplanar=None)
        self.assert_insufficient_without_measurements(false_result, "coplanarity_not_declared")
        self.assert_insufficient_without_measurements(missing_result, "coplanarity_not_declared")

    def test_reference_requires_positive_finite_physical_dimensions(self):
        for updates in (
            {"reference_width_cm": 0},
            {"reference_height_cm": -1},
            {"reference_width_cm": float("inf")},
        ):
            with self.subTest(updates=updates):
                result = self.estimate(
                    {**make_reference().model_dump(), **updates},
                    [(200, 50), (300, 50), (300, 130), (200, 130)],
                )
                self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def test_third_dimension_remains_unresolved(self):
        result = self.estimate(
            make_reference(), [(200, 50), (300, 50), (300, 130), (200, 130)]
        )
        self.assertEqual(result.third_dimension_cm, None)
        self.assertEqual(result.third_dimension_status, "unresolved")
        self.assertIn("third carton dimension is unresolved", result.uncertainty)

    def test_insufficient_information_contains_no_measurements(self):
        result = self.estimate(make_reference(), [])
        self.assert_insufficient_without_measurements(result, "invalid_geometry")

    def assert_insufficient_without_measurements(self, result, reason_code):
        self.assertEqual(result.status, "insufficient_information")
        self.assertEqual(result.reason_code, reason_code)
        self.assertIsNone(result.face_width_cm)
        self.assertIsNone(result.face_height_cm)
        self.assertIsNone(result.third_dimension_cm)
        self.assertFalse(result.is_estimate)


if __name__ == "__main__":
    unittest.main()

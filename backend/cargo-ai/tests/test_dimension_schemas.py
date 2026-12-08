"""Validation tests for Phase 1 physical carton dimensions."""

import unittest

from pydantic import ValidationError

from inventory.schemas import CartonRecord, MAX_DIMENSION_CM, ManualDimensionsRequest, PhysicalDimensions


def existing_yolo_carton() -> dict[str, object]:
    detection = {
        "class_name": "Carton",
        "confidence": 0.94,
        "bounding_box": {"x1": 10, "y1": 20, "x2": 100, "y2": 150},
    }
    return {
        "carton_id": "b1d7c2a0-b51d-4c63-81e3-c2c75bfabcc1",
        "source": "yolo",
        "class_name": detection["class_name"],
        "confidence": detection["confidence"],
        "bounding_box": detection["bounding_box"],
        "original_detection": detection,
        "review_status": "pending",
    }


def valid_dimensions(**updates: object) -> dict[str, object]:
    values: dict[str, object] = {
        "length": 32.5,
        "width": 24.0,
        "height": 18.0,
        "source": "manual",
        "is_estimate": False,
    }
    values.update(updates)
    return values


class PhysicalDimensionsSchemaTests(unittest.TestCase):
    def test_existing_carton_without_dimensions_remains_valid(self) -> None:
        carton = CartonRecord.model_validate(existing_yolo_carton())

        self.assertIsNone(carton.dimensions)

    def test_valid_manual_dimensions_default_to_cm_and_pending(self) -> None:
        dimensions = PhysicalDimensions.model_validate(valid_dimensions())

        self.assertEqual(dimensions.unit, "cm")
        self.assertEqual(dimensions.source, "manual")
        self.assertFalse(dimensions.is_estimate)
        self.assertEqual(dimensions.verification_status, "pending")
        self.assertEqual(
            dimensions.axis_provenance.model_dump(),
            {
                "length": {"source": "manual", "is_estimate": False},
                "width": {"source": "manual", "is_estimate": False},
                "height": {"source": "manual", "is_estimate": False},
            },
        )

    def test_valid_ai_dimensions_are_estimates_and_pending(self) -> None:
        dimensions = PhysicalDimensions.model_validate(
            valid_dimensions(source="ai", is_estimate=True)
        )

        self.assertEqual(dimensions.source, "ai")
        self.assertTrue(dimensions.is_estimate)
        self.assertEqual(dimensions.verification_status, "pending")
        self.assertTrue(all(
            getattr(dimensions.axis_provenance, axis).source == "ai"
            for axis in ("length", "width", "height")
        ))

    def test_mixed_opencv_and_manual_axis_provenance_derives_summary(self) -> None:
        dimensions = PhysicalDimensions.model_validate(
            valid_dimensions(
                axis_provenance={
                    "length": {"source": "opencv_planar_estimate", "is_estimate": True},
                    "width": {"source": "opencv_planar_estimate", "is_estimate": True},
                    "height": {"source": "manual", "is_estimate": False},
                }
            )
        )

        self.assertEqual(dimensions.source, "mixed")
        self.assertTrue(dimensions.is_estimate)
        self.assertEqual(dimensions.axis_provenance.length.source, "opencv_planar_estimate")
        self.assertEqual(dimensions.axis_provenance.height.source, "manual")

    def test_invalid_axis_source_estimate_pairs_are_rejected(self) -> None:
        for source, is_estimate in (("manual", True), ("opencv_planar_estimate", False)):
            axes = {
                "length": {"source": "manual", "is_estimate": False},
                "width": {"source": "manual", "is_estimate": False},
                "height": {"source": "manual", "is_estimate": False},
            }
            axes["length"] = {"source": source, "is_estimate": is_estimate}
            with self.subTest(source=source, is_estimate=is_estimate), self.assertRaises(ValidationError):
                PhysicalDimensions.model_validate(valid_dimensions(axis_provenance=axes))

    def test_axis_provenance_requires_all_three_axes(self) -> None:
        axes = {
            "length": {"source": "manual", "is_estimate": False},
            "width": {"source": "manual", "is_estimate": False},
        }
        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(valid_dimensions(axis_provenance=axes))

    def test_new_axis_provenance_accepts_manual_or_opencv_only(self) -> None:
        request = {
            "length": 32.5,
            "width": 24,
            "height": 18,
            "axis_provenance": {
                "length": {"source": "opencv_planar_estimate", "is_estimate": True},
                "width": {"source": "opencv_planar_estimate", "is_estimate": True},
                "height": {"source": "manual", "is_estimate": False},
            },
        }
        self.assertEqual(ManualDimensionsRequest.model_validate(request).axis_provenance.height.source, "manual")
        request["axis_provenance"]["height"] = {"source": "ai", "is_estimate": True}
        with self.assertRaises(ValidationError):
            ManualDimensionsRequest.model_validate(request)

    def test_legacy_ai_summary_is_preserved_and_mixed_requires_axis_metadata(self) -> None:
        legacy = PhysicalDimensions.model_validate(valid_dimensions(source="ai", is_estimate=True))
        self.assertEqual(legacy.source, "ai")
        self.assertTrue(legacy.is_estimate)
        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(valid_dimensions(source="mixed", is_estimate=True))

    def test_dimensions_reject_zero_and_negative_values(self) -> None:
        for field in ("length", "width", "height"):
            for invalid_value in (0, -0.1):
                with self.subTest(field=field, value=invalid_value):
                    with self.assertRaises(ValidationError):
                        PhysicalDimensions.model_validate(valid_dimensions(**{field: invalid_value}))

    def test_dimensions_reject_nan_and_infinity(self) -> None:
        for field in ("length", "width", "height"):
            for invalid_value in (float("nan"), float("inf"), float("-inf")):
                with self.subTest(field=field, value=invalid_value):
                    with self.assertRaises(ValidationError):
                        PhysicalDimensions.model_validate(valid_dimensions(**{field: invalid_value}))

    def test_only_centimetres_are_supported(self) -> None:
        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(valid_dimensions(unit="in"))

    def test_manual_and_ai_sources_must_match_estimate_flag(self) -> None:
        invalid_combinations = (("manual", True), ("ai", False))
        for source, is_estimate in invalid_combinations:
            with self.subTest(source=source, is_estimate=is_estimate):
                with self.assertRaises(ValidationError):
                    PhysicalDimensions.model_validate(
                        valid_dimensions(source=source, is_estimate=is_estimate)
                    )

    def test_invalid_verification_status_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(valid_dimensions(verification_status="confirmed"))

    def test_each_dimension_is_required_when_dimensions_are_supplied(self) -> None:
        for field in ("length", "width", "height"):
            values = valid_dimensions()
            del values[field]
            with self.subTest(missing=field):
                with self.assertRaises(ValidationError):
                    PhysicalDimensions.model_validate(values)

    def test_dimension_upper_limit_and_unexpected_fields(self) -> None:
        boundary = PhysicalDimensions.model_validate(
            valid_dimensions(length=MAX_DIMENSION_CM)
        )
        self.assertEqual(boundary.length, MAX_DIMENSION_CM)

        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(
                valid_dimensions(length=MAX_DIMENSION_CM + 0.01)
            )
        with self.assertRaises(ValidationError):
            PhysicalDimensions.model_validate(valid_dimensions(depth=12))


if __name__ == "__main__":
    unittest.main()

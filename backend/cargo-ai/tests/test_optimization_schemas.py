"""Focused validation tests for the future bin-packing contracts."""

import unittest
from uuid import UUID

from pydantic import ValidationError

from optimization.schemas import (
    MAX_CARTON_WEIGHT_KG,
    MAX_CONTAINER_OR_SUPPORT_LOAD_KG,
    CartonPackingInput,
    ContainerSpecification,
    PackingRequest,
    PackingResponse,
    PlacementResult,
    UnplacedCartonResult,
)


FIRST_ID = "11111111-1111-4111-8111-111111111111"
SECOND_ID = "22222222-2222-4222-8222-222222222222"


def container_data(**updates: object) -> dict[str, object]:
    values: dict[str, object] = {
        "internal_length_cm": 600,
        "internal_width_cm": 240,
        "internal_height_cm": 240,
    }
    values.update(updates)
    return values


def carton_data(carton_id: str = FIRST_ID, **updates: object) -> dict[str, object]:
    values: dict[str, object] = {
        "carton_id": carton_id,
        "length_cm": 32.5,
        "width_cm": 24,
        "height_cm": 18,
        "dimensions_verification_status": "verified",
        "support_eligible": False,
    }
    values.update(updates)
    return values


def valid_response_data(**updates: object) -> dict[str, object]:
    container = ContainerSpecification.model_validate(container_data())
    placement = PlacementResult.model_validate(
        {
            "carton_id": FIRST_ID,
            "x_cm": 0,
            "y_cm": 0,
            "z_cm": 0,
            "length_cm": 32.5,
            "width_cm": 24,
            "height_cm": 18,
        }
    )
    container_volume = 600 * 240 * 240
    occupied = 32.5 * 24 * 18
    utilization = occupied / container_volume * 100
    values: dict[str, object] = {
        "container": container,
        "placed_cartons": [placement],
        "unplaced_cartons": [],
        "total_carton_count": 1,
        "placed_carton_count": 1,
        "occupied_volume_cm3": occupied,
        "container_volume_cm3": container_volume,
        "volume_utilization_percentage": utilization,
        "score_components": {
            "carton_count_score": 1,
            "volume_utilization_score": utilization / 100,
            "balanced_score": (1 + utilization / 100) / 2,
        },
    }
    values.update(updates)
    return values


class OptimizationSchemaTests(unittest.TestCase):
    def test_container_dimensions_are_positive_finite_centimetres(self) -> None:
        valid = ContainerSpecification.model_validate(
            container_data(maximum_payload_weight_kg=28_000)
        )
        self.assertEqual(valid.internal_length_cm, 600)
        self.assertEqual(valid.maximum_payload_weight_kg, 28_000)

        for field in ("internal_length_cm", "internal_width_cm", "internal_height_cm"):
            for value in (0, -1, float("nan"), float("inf"), 1000.01):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    ContainerSpecification.model_validate(container_data(**{field: value}))

    def test_container_payload_is_optional_but_validated(self) -> None:
        self.assertIsNone(ContainerSpecification.model_validate(container_data()).maximum_payload_weight_kg)
        for value in (0, -1, float("nan"), float("inf"), MAX_CONTAINER_OR_SUPPORT_LOAD_KG + 1):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ContainerSpecification.model_validate(
                    container_data(maximum_payload_weight_kg=value)
                )

    def test_carton_requires_verified_complete_dimensions_and_explicit_support_eligibility(self) -> None:
        carton = CartonPackingInput.model_validate(carton_data())
        self.assertEqual((carton.length_cm, carton.width_cm, carton.height_cm), (32.5, 24, 18))
        self.assertFalse(carton.support_eligible)

        for missing in ("length_cm", "width_cm", "height_cm", "dimensions_verification_status", "support_eligible"):
            incomplete = carton_data()
            del incomplete[missing]
            with self.subTest(missing=missing), self.assertRaises(ValidationError):
                CartonPackingInput.model_validate(incomplete)
        with self.assertRaises(ValidationError):
            CartonPackingInput.model_validate(
                carton_data(dimensions_verification_status="pending")
            )

    def test_carton_numeric_fields_are_finite_positive_and_bounded(self) -> None:
        for field in ("length_cm", "width_cm", "height_cm"):
            for value in (0, -0.1, float("nan"), float("inf"), 1000.01):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    CartonPackingInput.model_validate(carton_data(**{field: value}))

        for field, maximum in (
            ("weight_kg", MAX_CARTON_WEIGHT_KG),
            ("maximum_supported_load_kg", MAX_CONTAINER_OR_SUPPORT_LOAD_KG),
        ):
            for value in (0, -1, float("nan"), float("inf"), maximum + 1):
                with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                    CartonPackingInput.model_validate(carton_data(**{field: value}))

    def test_unknown_fields_and_rotation_are_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            CartonPackingInput.model_validate(carton_data(rotation="xyz"))
        with self.assertRaises(ValidationError):
            ContainerSpecification.model_validate(container_data(depth_cm=200))

    def test_optional_support_constraints_do_not_imply_unknown_properties(self) -> None:
        # A positive declaration without capacity data is representable so the
        # future engine can decline stacking and still try floor placement.
        carton = CartonPackingInput.model_validate(carton_data(support_eligible=True))
        self.assertTrue(carton.support_eligible)
        self.assertIsNone(carton.maximum_supported_load_kg)
        self.assertIsNone(carton.maximum_stacking_height_cm)
        self.assertIsNone(carton.minimum_supported_base_area_percentage)

    def test_stacking_limits_and_base_area_percentage_are_validated(self) -> None:
        carton = CartonPackingInput.model_validate(
            carton_data(
                support_eligible=True,
                maximum_supported_load_kg=120,
                maximum_stacking_height_cm=200,
                minimum_supported_base_area_percentage=75,
            )
        )
        self.assertEqual(carton.minimum_supported_base_area_percentage, 75)
        with self.assertRaises(ValidationError):
            PackingRequest.model_validate(
                {
                    "container": container_data(),
                    "cartons": [carton_data(maximum_stacking_height_cm=241)],
                }
            )
        for value in (0, -1, 100.01, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                CartonPackingInput.model_validate(
                    carton_data(minimum_supported_base_area_percentage=value)
                )

    def test_packing_request_defaults_to_balanced_and_rejects_duplicate_ids(self) -> None:
        request = PackingRequest.model_validate(
            {"container": container_data(), "cartons": [carton_data()]}
        )
        self.assertEqual(request.objective, "balanced")
        self.assertEqual(request.cartons[0].carton_id, UUID(FIRST_ID))

        with self.assertRaises(ValidationError):
            PackingRequest.model_validate(
                {
                    "container": container_data(),
                    "cartons": [carton_data(), carton_data()],
                }
            )
        with self.assertRaises(ValidationError):
            PackingRequest.model_validate(
                {"container": container_data(), "cartons": [], "objective": "volume_only"}
            )

    def test_placement_preserves_original_dimensions_and_orientation(self) -> None:
        placement = PlacementResult.model_validate(
            {
                "carton_id": FIRST_ID,
                "x_cm": 1,
                "y_cm": 2,
                "z_cm": 3,
                "length_cm": 32.5,
                "width_cm": 24,
                "height_cm": 18,
            }
        )
        self.assertEqual(placement.orientation, "original_no_rotation")
        with self.assertRaises(ValidationError):
            PlacementResult.model_validate(
                {
                    "carton_id": FIRST_ID,
                    "x_cm": -1,
                    "y_cm": 0,
                    "z_cm": 0,
                    "length_cm": 1,
                    "width_cm": 1,
                    "height_cm": 1,
                }
            )
        with self.assertRaises(ValidationError):
            PlacementResult.model_validate(
                {
                    "carton_id": FIRST_ID,
                    "x_cm": 0,
                    "y_cm": 0,
                    "z_cm": 0,
                    "length_cm": 32.5,
                    "width_cm": 24,
                    "height_cm": 18,
                    "orientation": "rotated",
                }
            )

    def test_unplaced_result_requires_known_reason_and_explanation(self) -> None:
        result = UnplacedCartonResult.model_validate(
            {
                "carton_id": FIRST_ID,
                "reason_code": "stacking_properties_missing",
                "explanation": "No validated support data was available; floor placement did not fit.",
            }
        )
        self.assertEqual(result.reason_code, "stacking_properties_missing")
        for code in ("", "bad_reason"):
            with self.subTest(code=code), self.assertRaises(ValidationError):
                UnplacedCartonResult.model_validate(
                    {"carton_id": FIRST_ID, "reason_code": code, "explanation": "Not placed."}
                )

    def test_packing_response_validates_counts_volumes_bounds_and_no_overlap(self) -> None:
        response = PackingResponse.model_validate(valid_response_data())
        self.assertEqual(response.placed_carton_count, 1)
        self.assertEqual(response.safety_assessment, "not_assessed")

        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(valid_response_data(placed_carton_count=0))
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(valid_response_data(occupied_volume_cm3=1))
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(
                valid_response_data(volume_utilization_percentage=95)
            )

        placement = valid_response_data()["placed_cartons"][0].model_dump()
        outside = dict(placement, x_cm=590)
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(valid_response_data(placed_cartons=[outside]))

        second = dict(placement, carton_id=SECOND_ID, x_cm=1)
        data = valid_response_data(
            placed_cartons=[placement, second],
            total_carton_count=2,
            placed_carton_count=2,
            occupied_volume_cm3=2 * (32.5 * 24 * 18),
            volume_utilization_percentage=2 * (32.5 * 24 * 18) / (600 * 240 * 240) * 100,
        )
        data["score_components"] = {
            "carton_count_score": 1,
            "volume_utilization_score": data["volume_utilization_percentage"] / 100,
            "balanced_score": (1 + data["volume_utilization_percentage"] / 100) / 2,
        }
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(data)

    def test_payload_usage_is_only_reported_when_calculable(self) -> None:
        container = container_data(maximum_payload_weight_kg=100)
        placement = valid_response_data()["placed_cartons"][0].model_dump()
        placement["weight_kg"] = 30
        data = valid_response_data(
            container=container,
            placed_cartons=[placement],
            payload_usage={
                "weight_used_kg": 30,
                "maximum_payload_weight_kg": 100,
                "utilization_percentage": 30,
            },
        )
        PackingResponse.model_validate(data)

        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(valid_response_data(payload_usage={"weight_used_kg": 30}))
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(
                valid_response_data(
                    container=container,
                    placed_cartons=[dict(placement, weight_kg=None)],
                    payload_usage={
                        "weight_used_kg": 30,
                        "maximum_payload_weight_kg": 100,
                        "utilization_percentage": 30,
                    },
                )
            )

    def test_balanced_score_and_safety_claim_are_constrained(self) -> None:
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(
                valid_response_data(
                    score_components={
                        "carton_count_score": 1,
                        "volume_utilization_score": 0,
                        "balanced_score": 1,
                    }
                )
            )
        with self.assertRaises(ValidationError):
            PackingResponse.model_validate(valid_response_data(safety_assessment="validated_safe"))


if __name__ == "__main__":
    unittest.main()

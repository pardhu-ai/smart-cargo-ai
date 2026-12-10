"""Behavior tests for the pure deterministic 3D packing heuristic."""

import unittest

from optimization.packer import _overlaps, pack_cartons
from optimization.schemas import PackingRequest


def container(length=10, width=10, height=10, maximum_payload_weight_kg=None):
    return {
        "internal_length_cm": length,
        "internal_width_cm": width,
        "internal_height_cm": height,
        "maximum_payload_weight_kg": maximum_payload_weight_kg,
    }


def carton(
    carton_id,
    length=1,
    width=1,
    height=1,
    *,
    weight_kg=None,
    support_eligible=False,
    maximum_supported_load_kg=None,
    maximum_stacking_height_cm=None,
    minimum_supported_base_area_percentage=None,
):
    return {
        "carton_id": f"{carton_id:08d}-1111-4111-8111-111111111111",
        "length_cm": length,
        "width_cm": width,
        "height_cm": height,
        "dimensions_verification_status": "verified",
        "weight_kg": weight_kg,
        "support_eligible": support_eligible,
        "maximum_supported_load_kg": maximum_supported_load_kg,
        "maximum_stacking_height_cm": maximum_stacking_height_cm,
        "minimum_supported_base_area_percentage": minimum_supported_base_area_percentage,
    }


def request(container_spec=None, cartons=None):
    return PackingRequest.model_validate(
        {
            "container": container_spec if container_spec is not None else container(),
            "cartons": cartons if cartons is not None else [],
        }
    )


class PackingEngineTests(unittest.TestCase):
    def test_single_carton_starts_at_container_origin(self):
        result = pack_cartons(request(container(4, 3, 2), [carton(1, 2, 2, 1)]))

        self.assertEqual(result.placed_carton_count, 1)
        placement = result.placed_cartons[0]
        self.assertEqual((placement.x_cm, placement.y_cm, placement.z_cm), (0, 0, 0))
        self.assertEqual(result.unplaced_cartons, [])

    def test_multiple_cartons_use_candidate_boundary_points_without_overlap(self):
        result = pack_cartons(
            request(container(6, 2, 1), [carton(1, 3, 2, 1), carton(2, 3, 2, 1)])
        )

        self.assertEqual(result.placed_carton_count, 2)
        placements = result.placed_cartons
        self.assertEqual({item.x_cm for item in placements}, {0, 3})
        self.assertEqual({item.orientation for item in placements}, {"original_no_rotation"})
        for index, first in enumerate(placements):
            for second in placements[index + 1 :]:
                self.assertFalse(_placements_overlap(first, second))

    def test_exact_container_fit_is_accepted(self):
        result = pack_cartons(request(container(2, 3, 4), [carton(1, 2, 3, 4)]))
        self.assertEqual(result.placed_carton_count, 1)
        self.assertEqual(result.occupied_volume_cm3, 24)
        self.assertAlmostEqual(result.volume_utilization_percentage, 100)

    def test_container_boundary_rejection_is_reported(self):
        result = pack_cartons(request(container(2, 2, 2), [carton(1, 3, 2, 1)]))
        self.assertEqual(result.placed_carton_count, 0)
        self.assertEqual(result.unplaced_cartons[0].reason_code, "container_too_small")

    def test_edge_contact_is_allowed_but_positive_volume_overlap_is_not(self):
        new_carton = request(container(4, 2, 1), [carton(2)]).cartons[0]
        existing_carton = request(container(4, 2, 1), [carton(1, 2, 2, 1)]).cartons[0]
        from optimization.packer import _Placed

        existing = _Placed(existing_carton, 0, 0, 0)
        self.assertFalse(_overlaps(2, 0, 0, new_carton, existing))
        self.assertTrue(_overlaps(1.999, 0, 0, new_carton, existing))

    def test_no_rotation_is_used_even_if_rotated_carton_would_fit(self):
        result = pack_cartons(request(container(2, 3, 1), [carton(1, 3, 2, 1)]))
        self.assertEqual(result.placed_carton_count, 0)
        self.assertEqual(result.unplaced_cartons[0].reason_code, "container_too_small")

    def test_identical_inputs_produce_identical_output(self):
        data = request(
            container(5, 3, 2),
            [carton(3, 2, 2, 1), carton(1, 2, 1, 1), carton(2, 1, 2, 1)],
        )
        first = pack_cartons(data).model_dump(mode="json")
        second = pack_cartons(data).model_dump(mode="json")
        self.assertEqual(first, second)

    def test_floor_placement_needs_no_stacking_properties(self):
        result = pack_cartons(request(container(2, 2, 1), [carton(1, 2, 2, 1)]))
        self.assertEqual(result.placed_carton_count, 1)
        self.assertEqual(result.placed_cartons[0].z_cm, 0)
        self.assertEqual(result.safety_assessment, "partial_checks_only")

    def test_elevated_placement_requires_and_accepts_valid_support(self):
        base = carton(
            1,
            2,
            2,
            1,
            support_eligible=True,
            maximum_supported_load_kg=5,
            maximum_stacking_height_cm=1,
        )
        upper = carton(
            2,
            2,
            2,
            1,
            weight_kg=5,
            minimum_supported_base_area_percentage=100,
        )

        result = pack_cartons(request(container(2, 2, 2), [base, upper]))

        self.assertEqual(result.placed_carton_count, 2)
        upper_result = next(item for item in result.placed_cartons if str(item.carton_id).startswith("00000002"))
        self.assertEqual(upper_result.z_cm, 1)

    def test_missing_support_properties_leave_carton_unplaced(self):
        base = carton(1, 2, 2, 1, support_eligible=True)
        upper = carton(2, 2, 2, 1, weight_kg=1, minimum_supported_base_area_percentage=100)
        result = pack_cartons(request(container(2, 2, 2), [base, upper]))

        self.assertEqual(result.placed_carton_count, 1)
        self.assertEqual(result.unplaced_cartons[0].reason_code, "stacking_properties_missing")

    def test_missing_upper_weight_prevents_elevated_placement(self):
        base = carton(1, 2, 2, 1, support_eligible=True, maximum_supported_load_kg=100)
        upper = carton(2, 2, 2, 1, minimum_supported_base_area_percentage=100)
        result = pack_cartons(request(container(2, 2, 2), [base, upper]))
        self.assertEqual(result.unplaced_cartons[0].reason_code, "stacking_properties_missing")

    def test_insufficient_support_area_is_rejected(self):
        tall = carton(1, 1, 1, 2)
        short = carton(2, 1, 1, 1)
        target = carton(3, 1, 2, 1, weight_kg=1, minimum_supported_base_area_percentage=75)

        result = pack_cartons(request(container(1, 2, 3), [tall, short, target]))

        self.assertEqual(result.placed_carton_count, 2)
        self.assertIn("insufficient_base_support", {item.reason_code for item in result.unplaced_cartons})

    def test_maximum_supported_load_is_enforced_conservatively(self):
        base = carton(1, 2, 2, 1, support_eligible=True, maximum_supported_load_kg=4)
        upper = carton(2, 2, 2, 1, weight_kg=5, minimum_supported_base_area_percentage=100)
        result = pack_cartons(request(container(2, 2, 2), [base, upper]))
        self.assertEqual(result.unplaced_cartons[0].reason_code, "support_capacity_exceeded")

    def test_maximum_stacking_height_is_enforced(self):
        base = carton(
            1,
            2,
            2,
            1,
            support_eligible=True,
            maximum_supported_load_kg=100,
            maximum_stacking_height_cm=0.5,
        )
        upper = carton(2, 2, 2, 1, weight_kg=1, minimum_supported_base_area_percentage=100)
        result = pack_cartons(request(container(2, 2, 2), [base, upper]))
        self.assertEqual(result.unplaced_cartons[0].reason_code, "stacking_height_exceeded")

    def test_multiple_supporters_each_bear_the_full_added_weight(self):
        left = carton(1, 1, 2, 1, support_eligible=True, maximum_supported_load_kg=4)
        right = carton(2, 1, 2, 1, support_eligible=True, maximum_supported_load_kg=3)
        upper = carton(3, 2, 2, 1, weight_kg=4, minimum_supported_base_area_percentage=100)
        result = pack_cartons(request(container(2, 2, 2), [left, right, upper]))

        # Full load is conservatively charged to both supporters; the weaker
        # one cannot be assigned an unverified proportional share.
        self.assertEqual(result.placed_carton_count, 2)
        self.assertIn("support_capacity_exceeded", {item.reason_code for item in result.unplaced_cartons})

    def test_load_propagates_through_stack_to_every_ancestor(self):
        base = carton(
            1, 2, 2, 1, support_eligible=True,
            maximum_supported_load_kg=5,
            maximum_stacking_height_cm=2,
        )
        middle = carton(
            2, 2, 2, 1, weight_kg=4,
            support_eligible=True,
            maximum_supported_load_kg=10,
            minimum_supported_base_area_percentage=100,
            maximum_stacking_height_cm=1,
        )
        top = carton(
            3, 2, 2, 1, weight_kg=2,
            minimum_supported_base_area_percentage=100,
        )

        result = pack_cartons(request(container(2, 2, 3), [base, middle, top]))

        self.assertEqual(result.placed_carton_count, 2)
        self.assertEqual(
            next(
                item
                for item in result.unplaced_cartons
                if str(item.carton_id) == top["carton_id"]
            ).reason_code,
            "support_capacity_exceeded",
        )

    def test_payload_is_enforced_only_when_all_carton_weights_are_known(self):
        weighted = [carton(1, 2, 1, 1, weight_kg=3), carton(2, 2, 1, 1, weight_kg=3)]
        limited = pack_cartons(request(container(4, 1, 1, maximum_payload_weight_kg=5), weighted))
        self.assertEqual(limited.placed_carton_count, 1)
        self.assertEqual(limited.unplaced_cartons[0].reason_code, "payload_limit_exceeded")
        self.assertEqual(limited.payload_usage.weight_used_kg, 3)
        self.assertEqual(limited.payload_usage.utilization_percentage, 60)

        unknown_weight = [carton(1, 2, 1, 1, weight_kg=4), carton(2, 2, 1, 1)]
        not_calculable = pack_cartons(
            request(container(4, 1, 1, maximum_payload_weight_kg=5), unknown_weight)
        )
        self.assertEqual(not_calculable.placed_carton_count, 2)
        self.assertIsNone(not_calculable.payload_usage)

    def test_unplaced_carton_has_machine_reason_and_explanation(self):
        result = pack_cartons(request(container(1, 1, 1), [carton(1, 2, 1, 1)]))
        self.assertEqual(result.unplaced_cartons[0].reason_code, "container_too_small")
        self.assertTrue(result.unplaced_cartons[0].explanation)

    def test_empty_input_returns_zero_utilization(self):
        result = pack_cartons(request(container(4, 3, 2), []))
        self.assertEqual(result.total_carton_count, 0)
        self.assertEqual(result.placed_carton_count, 0)
        self.assertEqual(result.occupied_volume_cm3, 0)
        self.assertEqual(result.volume_utilization_percentage, 0)


def _placements_overlap(first, second):
    return (
        first.x_cm < second.x_cm + second.length_cm
        and second.x_cm < first.x_cm + first.length_cm
        and first.y_cm < second.y_cm + second.width_cm
        and second.y_cm < first.y_cm + first.width_cm
        and first.z_cm < second.z_cm + second.height_cm
        and second.z_cm < first.z_cm + first.height_cm
    )


if __name__ == "__main__":
    unittest.main()

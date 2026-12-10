"""Unit tests for inventory-backed optimization orchestration."""

import unittest
from uuid import UUID
from unittest.mock import patch

from inventory.schemas import CreateInventoryRequest, ManualDimensionsRequest
from inventory.service import InventoryService
from optimization.packer import pack_cartons
from optimization.schemas import ContainerSpecification
from optimization.service import (
    OptimizationInventoryNotConfirmed,
    OptimizationInventoryNotFound,
    OptimizationInventoryNotReady,
    OptimizationService,
)


def detection_request(carton_count: int = 1) -> CreateInventoryRequest:
    detections = [
        {
            "class_name": "Carton",
            "confidence": 0.95,
            "bounding_box": {
                "x1": 10 + index * 30,
                "y1": 20,
                "x2": 30 + index * 30,
                "y2": 40,
            },
        }
        for index in range(carton_count)
    ]
    return CreateInventoryRequest.model_validate(
        {
            "source_detection": {
                "model_name": "yolo26n",
                "image_width": max(100, 50 + carton_count * 30),
                "image_height": 100,
                "total_carton_detections": carton_count,
                "detections": detections,
            }
        }
    )


def dimensions_request(axis_provenance=None) -> ManualDimensionsRequest:
    values = {"length": 20, "width": 15, "height": 10, "unit": "cm"}
    if axis_provenance is not None:
        values["axis_provenance"] = axis_provenance
    return ManualDimensionsRequest.model_validate(values)


class OptimizationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inventory_service = InventoryService()
        self.optimization_service = OptimizationService(self.inventory_service)

    def create_confirmed_inventory(self, carton_count: int = 1, *, axis_provenance=None):
        inventory = self.inventory_service.create(detection_request(carton_count))
        for carton in inventory.cartons:
            self.inventory_service.set_manual_dimensions(
                inventory.inventory_id,
                carton.carton_id,
                dimensions_request(axis_provenance),
            )
            self.inventory_service.verify_dimensions(inventory.inventory_id, carton.carton_id)
            self.inventory_service.verify_carton(inventory.inventory_id, carton.carton_id)
        return self.inventory_service.confirm(inventory.inventory_id)

    @staticmethod
    def container() -> ContainerSpecification:
        return ContainerSpecification(
            internal_length_cm=100,
            internal_width_cm=100,
            internal_height_cm=100,
            maximum_payload_weight_kg=500,
        )

    def test_confirmed_inventory_with_verified_cartons_is_optimized(self) -> None:
        inventory = self.create_confirmed_inventory(carton_count=2)

        result = self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(result.packing_response.total_carton_count, 2)
        self.assertEqual(result.packing_response.placed_carton_count, 2)
        self.assertEqual(result.packing_response.occupied_volume_cm3, 6000)
        self.assertEqual(result.packing_response.safety_assessment, "partial_checks_only")
        self.assertEqual(
            {item.carton_id for item in result.packing_response.placed_cartons},
            {item.carton_id for item in inventory.cartons},
        )

    def test_draft_inventory_is_rejected(self) -> None:
        inventory = self.inventory_service.create(detection_request())

        with self.assertRaises(OptimizationInventoryNotConfirmed):
            self.optimization_service.optimize(inventory.inventory_id, self.container())

    def test_missing_inventory_is_rejected_with_domain_error(self) -> None:
        with self.assertRaises(OptimizationInventoryNotFound):
            self.optimization_service.optimize(UUID(int=999), self.container())

    def test_missing_dimensions_are_reported_for_confirmed_corrupt_inventory(self) -> None:
        inventory = self.create_confirmed_inventory()
        self.inventory_service._sessions[inventory.inventory_id].cartons[0].dimensions = None

        with self.assertRaises(OptimizationInventoryNotReady) as raised:
            self.optimization_service.optimize(inventory.inventory_id, self.container())

        issue = raised.exception.issues[0]
        self.assertEqual(issue.carton_id, inventory.cartons[0].carton_id)
        self.assertEqual(issue.reason_codes, ("dimensions_missing",))

    def test_incomplete_dimensions_are_rejected_defensively(self) -> None:
        inventory = self.create_confirmed_inventory()
        self.inventory_service._sessions[inventory.inventory_id].cartons[0].dimensions.length = None

        with self.assertRaises(OptimizationInventoryNotReady) as raised:
            self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(raised.exception.issues[0].reason_codes, ("dimensions_incomplete",))
        self.assertEqual(raised.exception.issues[0].missing_axes, ("length",))

    def test_unverified_dimensions_are_rejected(self) -> None:
        inventory = self.create_confirmed_inventory()
        stored = self.inventory_service._sessions[inventory.inventory_id].cartons[0]
        stored.dimensions.verification_status = "pending"

        with self.assertRaises(OptimizationInventoryNotReady) as raised:
            self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(raised.exception.issues[0].reason_codes, ("dimensions_not_verified",))

    def test_unverified_carton_review_is_rejected(self) -> None:
        inventory = self.create_confirmed_inventory()
        self.inventory_service._sessions[inventory.inventory_id].cartons[0].review_status = "pending"

        with self.assertRaises(OptimizationInventoryNotReady) as raised:
            self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(raised.exception.issues[0].reason_codes, ("carton_review_not_verified",))

    def test_mixed_dimension_provenance_is_preserved_in_service_result(self) -> None:
        mixed = {
            "length": {"source": "opencv_planar_estimate", "is_estimate": True},
            "width": {"source": "opencv_planar_estimate", "is_estimate": True},
            "height": {"source": "manual", "is_estimate": False},
        }
        inventory = self.create_confirmed_inventory(axis_provenance=mixed)

        result = self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(len(result.dimension_provenance), 1)
        self.assertEqual(result.dimension_provenance[0].carton_id, inventory.cartons[0].carton_id)
        self.assertEqual(
            result.provenance_by_carton_id[str(inventory.cartons[0].carton_id)].model_dump(),
            mixed,
        )

    def test_optional_weight_and_support_metadata_are_not_invented(self) -> None:
        inventory = self.create_confirmed_inventory()
        result = self.optimization_service.optimize(
            inventory.inventory_id,
            self.container(),
        )

        placed = result.packing_response.placed_cartons[0]
        self.assertIsNone(placed.weight_kg)
        self.assertIsNone(result.packing_response.payload_usage)
        self.assertEqual(result.packing_response.safety_assessment, "partial_checks_only")

    def test_container_and_inventory_cartons_are_forwarded_to_packer(self) -> None:
        inventory = self.create_confirmed_inventory()
        container_spec = self.container()

        with patch("optimization.service.pack_cartons", wraps=pack_cartons) as mocked_packer:
            self.optimization_service.optimize(inventory.inventory_id, container_spec)

        mocked_packer.assert_called_once()
        forwarded_request = mocked_packer.call_args.args[0]
        self.assertEqual(forwarded_request.container, container_spec)
        self.assertEqual(len(forwarded_request.cartons), 1)
        self.assertEqual(forwarded_request.cartons[0].carton_id, inventory.cartons[0].carton_id)
        self.assertEqual(forwarded_request.cartons[0].length_cm, inventory.cartons[0].dimensions.length)
        self.assertIsNone(forwarded_request.cartons[0].weight_kg)
        self.assertFalse(forwarded_request.cartons[0].support_eligible)

    def test_optimization_does_not_mutate_inventory_records(self) -> None:
        inventory = self.create_confirmed_inventory(axis_provenance={
            "length": {"source": "opencv_planar_estimate", "is_estimate": True},
            "width": {"source": "opencv_planar_estimate", "is_estimate": True},
            "height": {"source": "manual", "is_estimate": False},
        })
        before = self.inventory_service.get(inventory.inventory_id).model_dump(mode="json")

        self.optimization_service.optimize(inventory.inventory_id, self.container())

        after = self.inventory_service.get(inventory.inventory_id).model_dump(mode="json")
        self.assertEqual(after, before)

    def test_confirmed_empty_inventory_uses_existing_empty_policy(self) -> None:
        inventory = self.inventory_service.confirm(
            self.inventory_service.create(detection_request(carton_count=0)).inventory_id
        )

        result = self.optimization_service.optimize(inventory.inventory_id, self.container())

        self.assertEqual(result.packing_response.total_carton_count, 0)
        self.assertEqual(result.packing_response.placed_carton_count, 0)
        self.assertEqual(result.packing_response.volume_utilization_percentage, 0)
        self.assertEqual(result.dimension_provenance, ())


if __name__ == "__main__":
    unittest.main()

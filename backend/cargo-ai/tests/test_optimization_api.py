"""HTTP contract tests for the inventory-backed optimization endpoint."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.main import app
from inventory.service import InventoryService
from optimization.service import OptimizationService


def source_detection_payload(carton_count: int = 1) -> dict[str, object]:
    detections = [
        {
            "class_name": "Carton",
            "confidence": 0.96,
            "bounding_box": {
                "x1": 10 + index * 30,
                "y1": 10,
                "x2": 30 + index * 30,
                "y2": 30,
            },
        }
        for index in range(carton_count)
    ]
    return {
        "source_detection": {
            "model_name": "yolo26n",
            "image_width": max(100, 50 + carton_count * 30),
            "image_height": 100,
            "total_carton_detections": carton_count,
            "detections": detections,
        }
    }


class OptimizationApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.groq_service = SimpleNamespace(
            is_configured=True,
            analyze=AsyncMock(return_value={}),
            close=AsyncMock(),
        )
        cls.groq_patch = patch(
            "app.main.GroqVisionService.from_environment", return_value=cls.groq_service
        )
        cls.groq_patch.start()
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)
        cls.groq_patch.stop()

    def setUp(self) -> None:
        inventory_service = InventoryService()
        self.client.app.state.inventory_service = inventory_service
        self.client.app.state.optimization_service = OptimizationService(inventory_service)

    def create_inventory(self, count: int = 1) -> dict[str, object]:
        response = self.client.post(
            "/api/v1/inventory/sessions", json=source_detection_payload(count)
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def make_confirmed(self, inventory_id: str) -> dict[str, object]:
        inventory = self.client.get(f"/api/v1/inventory/sessions/{inventory_id}").json()
        for carton in inventory["cartons"]:
            carton_id = carton["carton_id"]
            base = f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}"
            self.assertEqual(
                self.client.put(
                    f"{base}/dimensions",
                    json={"length": 20, "width": 15, "height": 10, "unit": "cm"},
                ).status_code,
                200,
            )
            self.assertEqual(self.client.post(f"{base}/dimensions/verify").status_code, 200)
            self.assertEqual(self.client.post(f"{base}/verify").status_code, 200)
        response = self.client.post(f"/api/v1/inventory/sessions/{inventory_id}/confirm")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    @staticmethod
    def container_payload(**updates: object) -> dict[str, object]:
        payload: dict[str, object] = {
            "internal_length_cm": 100,
            "internal_width_cm": 100,
            "internal_height_cm": 100,
            "maximum_payload_weight_kg": 500,
        }
        payload.update(updates)
        return payload

    def pack(self, inventory_id: str, body: dict[str, object] | None = None):
        return self.client.post(
            f"/api/v1/optimization/inventory/{inventory_id}/pack",
            json=body if body is not None else self.container_payload(),
        )

    def test_success_returns_placements_metrics_scores_and_inventory_provenance(self) -> None:
        inventory = self.create_inventory()
        self.make_confirmed(inventory["inventory_id"])

        response = self.pack(inventory["inventory_id"])

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        packing = body["packing"]
        self.assertEqual(packing["total_carton_count"], 1)
        self.assertEqual(packing["placed_carton_count"], 1)
        self.assertEqual(len(packing["placed_cartons"]), 1)
        self.assertEqual(packing["safety_assessment"], "partial_checks_only")
        self.assertIn("score_components", packing)
        self.assertEqual(body["dimension_provenance"][0]["carton_id"], inventory["cartons"][0]["carton_id"])
        self.assertEqual(body["dimension_provenance"][0]["axis_provenance"]["length"]["source"], "manual")

    def test_client_cannot_supply_carton_dimensions_or_weights(self) -> None:
        inventory = self.create_inventory()
        self.make_confirmed(inventory["inventory_id"])

        response = self.pack(
            inventory["inventory_id"],
            {**self.container_payload(), "cartons": [{"length_cm": 999, "weight_kg": 1}]},
        )

        self.assertEqual(response.status_code, 422)

    def test_missing_inventory_returns_404(self) -> None:
        response = self.pack(str(UUID(int=999)))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Inventory session not found.")

    def test_draft_inventory_returns_409(self) -> None:
        inventory = self.create_inventory()

        response = self.pack(inventory["inventory_id"])

        self.assertEqual(response.status_code, 409)
        self.assertIn("confirmed", response.json()["detail"])

    def test_incomplete_dimensions_return_carton_specific_readiness_error(self) -> None:
        inventory = self.create_inventory()
        confirmed = self.make_confirmed(inventory["inventory_id"])
        carton_id = UUID(confirmed["cartons"][0]["carton_id"])
        self.client.app.state.inventory_service._sessions[
            UUID(inventory["inventory_id"])
        ].cartons[0].dimensions.length = None

        response = self.pack(inventory["inventory_id"])

        self.assertEqual(response.status_code, 409)
        failure = response.json()["detail"]["carton_failures"][0]
        self.assertEqual(failure["carton_id"], str(carton_id))
        self.assertIn("dimensions_incomplete", failure["reason_codes"])
        self.assertEqual(failure["missing_axes"], ["length"])

    def test_unverified_review_and_dimensions_are_reported(self) -> None:
        inventory = self.create_inventory()
        confirmed = self.make_confirmed(inventory["inventory_id"])
        stored = self.client.app.state.inventory_service._sessions[
            UUID(inventory["inventory_id"])
        ].cartons[0]
        stored.review_status = "pending"
        stored.dimensions.verification_status = "pending"

        response = self.pack(inventory["inventory_id"])

        self.assertEqual(response.status_code, 409)
        reasons = response.json()["detail"]["carton_failures"][0]["reason_codes"]
        self.assertIn("carton_review_not_verified", reasons)
        self.assertIn("dimensions_not_verified", reasons)
        self.assertEqual(confirmed["status"], "confirmed")

    def test_malformed_container_is_rejected(self) -> None:
        inventory = self.create_inventory()
        self.make_confirmed(inventory["inventory_id"])

        response = self.pack(
            inventory["inventory_id"],
            {**self.container_payload(), "internal_width_cm": -1},
        )

        self.assertEqual(response.status_code, 422)

    def test_empty_confirmed_inventory_returns_empty_valid_packing(self) -> None:
        inventory = self.create_inventory(count=0)
        confirmed = self.client.post(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/confirm"
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)

        response = self.pack(inventory["inventory_id"])

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["packing"]["total_carton_count"], 0)
        self.assertEqual(response.json()["packing"]["placed_cartons"], [])
        self.assertEqual(response.json()["dimension_provenance"], [])

    def test_reopened_inventory_cannot_be_packed_until_reconfirmed(self) -> None:
        inventory = self.create_inventory()
        confirmed = self.make_confirmed(inventory["inventory_id"])
        carton_id = confirmed["cartons"][0]["carton_id"]
        mutation = self.client.patch(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/cartons/{carton_id}",
            json={"class_name": "Updated carton"},
        )
        self.assertEqual(mutation.status_code, 200)
        self.assertEqual(self.pack(inventory["inventory_id"]).status_code, 409)

    def test_stale_snapshot_during_packing_is_rejected(self) -> None:
        from unittest.mock import patch

        inventory = self.create_inventory()
        confirmed = self.make_confirmed(inventory["inventory_id"])
        inventory_id = UUID(inventory["inventory_id"])
        image_id = UUID(confirmed["primary_image_id"])
        service = self.client.app.state.inventory_service
        original_pack = __import__("optimization.service", fromlist=["pack_cartons"]).pack_cartons

        def edit_during_pack(request):
            service.add_carton_to_image(
                inventory_id, image_id, __import__("inventory.schemas", fromlist=["AddCartonRequest"]).AddCartonRequest(class_name="Concurrent carton")
            )
            return original_pack(request)

        with patch("optimization.service.pack_cartons", side_effect=edit_during_pack):
            response = self.pack(str(inventory_id))

        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("changed while packing", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()

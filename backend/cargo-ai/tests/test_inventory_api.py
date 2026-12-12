"""API tests for temporary cargo inventory and carton verification."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.main import app
from inventory.schemas import MAX_CARTONS_PER_INVENTORY, PhysicalDimensions
from inventory.service import InventoryService


def source_detection_payload() -> dict[str, object]:
    detections = [
        {
            "class_name": "Carton",
            "confidence": 0.96,
            "bounding_box": {"x1": 20, "y1": 30, "x2": 150, "y2": 180},
        },
        {
            "class_name": "Carton",
            "confidence": 0.84,
            "bounding_box": {"x1": 200, "y1": 100, "x2": 400, "y2": 350},
        },
    ]
    return {
        "source_detection": {
            "model_name": "yolo26n",
            "image_width": 640,
            "image_height": 480,
            "total_carton_detections": len(detections),
            "detections": detections,
            "inference_time_ms": 12.4,
        }
    }


class InventoryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.groq_service = SimpleNamespace(
            is_configured=True,
            analyze=AsyncMock(return_value={}),
            close=AsyncMock(),
        )
        cls.groq_factory_patch = patch(
            "app.main.GroqVisionService.from_environment",
            return_value=cls.groq_service,
        )
        cls.groq_factory_patch.start()
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client_context.__exit__(None, None, None)
        cls.groq_factory_patch.stop()

    def setUp(self) -> None:
        self.client.app.state.inventory_service = InventoryService()

    def create_inventory(self, body: dict[str, object] | None = None):
        response = self.client.post(
            "/api/v1/inventory/sessions",
            json=body if body is not None else source_detection_payload(),
        )
        return response

    def add_manual_carton(self, inventory_id: str) -> dict[str, object]:
        response = self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons",
            json={"class_name": "Carton"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["cartons"][-1]

    def put_dimensions(self, inventory_id: str, carton_id: str, **values: object):
        dimensions = {"length": 32.5, "width": 24, "height": 18, "unit": "cm"}
        dimensions.update(values)
        return self.client.put(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions",
            json=dimensions,
        )

    def make_carton_confirmable(self, inventory_id: str, carton_id: str, *, provenance=None) -> None:
        base = f"/api/v1/inventory/sessions/{inventory_id}"
        self.client.put(
            f"{base}/cartons/{carton_id}/dimensions",
            json={
                "length": 32.5,
                "width": 24,
                "height": 18,
                "unit": "cm",
                **({"axis_provenance": provenance} if provenance is not None else {}),
            },
        )
        self.client.post(f"{base}/cartons/{carton_id}/dimensions/verify")
        self.client.post(f"{base}/cartons/{carton_id}/verify")

    def make_inventory_confirmable(self, inventory_id: str) -> None:
        inventory = self.client.get(f"/api/v1/inventory/sessions/{inventory_id}").json()
        for carton in inventory["cartons"]:
            self.make_carton_confirmable(inventory_id, carton["carton_id"])

    def test_create_generates_unique_yolo_records_and_preserves_original_values(self) -> None:
        response = self.create_inventory()

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["status"], "draft")
        self.assertEqual(body["carton_count"], 2)
        carton_ids = [UUID(carton["carton_id"]) for carton in body["cartons"]]
        self.assertEqual(len(set(carton_ids)), 2)
        for carton, source in zip(body["cartons"], source_detection_payload()["source_detection"]["detections"]):
            self.assertEqual(carton["source"], "yolo")
            self.assertEqual(carton["review_status"], "pending")
            self.assertEqual(carton["confidence"], source["confidence"])
            self.assertEqual(carton["bounding_box"], source["bounding_box"])
            self.assertEqual(carton["original_detection"]["confidence"], source["confidence"])
            self.assertEqual(carton["original_detection"]["bounding_box"], source["bounding_box"])

    def test_groq_estimate_is_not_accepted_as_inventory_input(self) -> None:
        body = source_detection_payload()
        body["groq_analysis"] = {
            "carton_count_estimate": {"value": 100, "is_ai_estimate": True, "verified": False}
        }

        response = self.create_inventory(body)

        self.assertEqual(response.status_code, 422)

    def test_get_inventory_and_unknown_session(self) -> None:
        created = self.create_inventory().json()
        retrieved = self.client.get(f"/api/v1/inventory/sessions/{created['inventory_id']}")
        missing = self.client.get("/api/v1/inventory/sessions/00000000-0000-0000-0000-000000000001")

        self.assertEqual(retrieved.status_code, 200)
        self.assertEqual(retrieved.json(), created)
        self.assertEqual(missing.status_code, 404)

    def test_add_manual_carton_with_optional_box_and_null_confidence(self) -> None:
        created = self.create_inventory().json()
        response = self.client.post(
            f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons",
            json={"class_name": "Carton"},
        )

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["carton_count"], 3)
        manual = body["cartons"][-1]
        self.assertEqual(manual["source"], "manual")
        self.assertIsNone(manual["confidence"])
        self.assertIsNone(manual["bounding_box"])
        self.assertIsNone(manual["original_detection"])
        self.assertEqual(manual["review_status"], "pending")
        UUID(manual["carton_id"])

    def test_edit_updates_current_values_but_preserves_original_detection(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        updated_box = {"x1": 25, "y1": 35, "x2": 155, "y2": 185}
        response = self.client.patch(
            f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton['carton_id']}",
            json={"class_name": "Package", "bounding_box": updated_box},
        )

        self.assertEqual(response.status_code, 200, response.text)
        updated = next(item for item in response.json()["cartons"] if item["carton_id"] == carton["carton_id"])
        self.assertEqual(updated["class_name"], "Package")
        self.assertEqual(updated["bounding_box"], updated_box)
        self.assertEqual(updated["confidence"], 0.96)
        self.assertEqual(updated["original_detection"]["confidence"], 0.96)
        self.assertEqual(updated["original_detection"]["bounding_box"], carton["bounding_box"])

    def test_edit_rejects_empty_patch_and_confidence_changes(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        base = f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton_id}"

        self.assertEqual(self.client.patch(base, json={}).status_code, 422)
        self.assertEqual(self.client.patch(base, json={"confidence": 0.1}).status_code, 422)

    def test_invalid_detection_confidence_box_dimensions_count_and_limit(self) -> None:
        cases = []

        invalid_confidence = source_detection_payload()
        invalid_confidence["source_detection"]["detections"][0]["confidence"] = 1.01
        cases.append(invalid_confidence)

        negative_confidence = source_detection_payload()
        negative_confidence["source_detection"]["detections"][0]["confidence"] = -0.01
        cases.append(negative_confidence)

        invalid_negative_box = source_detection_payload()
        invalid_negative_box["source_detection"]["detections"][0]["bounding_box"]["x1"] = -1
        cases.append(invalid_negative_box)

        invalid_box = source_detection_payload()
        invalid_box["source_detection"]["detections"][0]["bounding_box"]["x2"] = 641
        cases.append(invalid_box)

        invalid_order = source_detection_payload()
        invalid_order["source_detection"]["detections"][0]["bounding_box"]["x2"] = 10
        cases.append(invalid_order)

        invalid_dimensions = source_detection_payload()
        invalid_dimensions["source_detection"]["image_width"] = 7000
        invalid_dimensions["source_detection"]["image_height"] = 7000
        cases.append(invalid_dimensions)

        invalid_count = source_detection_payload()
        invalid_count["source_detection"]["total_carton_detections"] = 1
        cases.append(invalid_count)

        too_many = source_detection_payload()
        too_many_detections = too_many["source_detection"]["detections"] * (
            MAX_CARTONS_PER_INVENTORY // 2 + 1
        )
        too_many["source_detection"]["detections"] = too_many_detections
        too_many["source_detection"]["total_carton_detections"] = len(too_many_detections)
        cases.append(too_many)

        for payload in cases:
            with self.subTest(payload=payload):
                self.assertEqual(self.create_inventory(payload).status_code, 422)

    def test_manual_carton_limit_is_enforced(self) -> None:
        body = source_detection_payload()
        detections = body["source_detection"]["detections"]
        body["source_detection"]["detections"] = (detections * (MAX_CARTONS_PER_INVENTORY // len(detections) + 1))[
            :MAX_CARTONS_PER_INVENTORY
        ]
        body["source_detection"]["total_carton_detections"] = MAX_CARTONS_PER_INVENTORY
        created = self.create_inventory(body)
        self.assertEqual(created.status_code, 201, created.text)

        response = self.client.post(
            f"/api/v1/inventory/sessions/{created.json()['inventory_id']}/cartons",
            json={"class_name": "Carton"},
        )

        self.assertEqual(response.status_code, 422)

    def test_manual_dimensions_on_yolo_carton_preserve_existing_fields(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        verified = self.client.post(f"{inventory_url}/cartons/{carton['carton_id']}/verify")
        before = next(item for item in verified.json()["cartons"] if item["carton_id"] == carton["carton_id"])

        response = self.put_dimensions(created["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(updated["dimensions"], {
            "length": 32.5,
            "width": 24.0,
            "height": 18.0,
            "unit": "cm",
            "source": "manual",
            "is_estimate": False,
            "verification_status": "pending",
            "axis_provenance": {
                "length": {"source": "manual", "is_estimate": False},
                "width": {"source": "manual", "is_estimate": False},
                "height": {"source": "manual", "is_estimate": False},
            },
        })
        for field in (
            "carton_id",
            "source",
            "class_name",
            "confidence",
            "bounding_box",
            "original_detection",
            "review_status",
        ):
            self.assertEqual(updated[field], before[field], field)

    def test_manual_dimensions_can_be_saved_to_manual_carton_without_box(self) -> None:
        created = self.create_inventory().json()
        carton = self.add_manual_carton(created["inventory_id"])

        response = self.put_dimensions(created["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["source"], "manual")
        self.assertIsNone(result["confidence"])
        self.assertIsNone(result["bounding_box"])
        self.assertEqual(result["dimensions"]["source"], "manual")
        self.assertEqual(result["dimensions"]["verification_status"], "pending")
        self.assertTrue(all(
            result["dimensions"]["axis_provenance"][axis]["source"] == "manual"
            for axis in ("length", "width", "height")
        ))

    def test_manual_dimensions_replace_existing_values(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        self.put_dimensions(created["inventory_id"], carton_id)

        response = self.put_dimensions(
            created["inventory_id"], carton_id, length=40, width=25, height=20
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {key: response.json()["dimensions"][key] for key in ("length", "width", "height")},
            {"length": 40.0, "width": 25.0, "height": 20.0},
        )

    def test_manual_update_resets_existing_dimension_verification(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        inventory_id = created["inventory_id"]
        self.put_dimensions(inventory_id, carton_id)
        session = self.client.app.state.inventory_service._sessions[UUID(inventory_id)]
        stored_carton = next(item for item in session.cartons if str(item.carton_id) == carton_id)
        stored_carton.dimensions.verification_status = "verified"

        response = self.put_dimensions(inventory_id, carton_id, length=35)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["dimensions"]["verification_status"], "pending")

    def test_mixed_opencv_manual_dimensions_are_saved_with_per_axis_provenance(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        provenance = {
            "length": {"source": "opencv_planar_estimate", "is_estimate": True},
            "width": {"source": "opencv_planar_estimate", "is_estimate": True},
            "height": {"source": "manual", "is_estimate": False},
        }

        response = self.put_dimensions(
            created["inventory_id"], carton_id, axis_provenance=provenance
        )

        self.assertEqual(response.status_code, 200, response.text)
        dimensions = response.json()["dimensions"]
        self.assertEqual(dimensions["source"], "mixed")
        self.assertTrue(dimensions["is_estimate"])
        self.assertEqual(dimensions["axis_provenance"], provenance)
        self.assertEqual(dimensions["verification_status"], "pending")

    def test_partial_length_update_preserves_other_axis_values_and_provenance(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_id = created["inventory_id"]
        self.put_dimensions(
            inventory_id,
            carton["carton_id"],
            axis_provenance={
                "length": {"source": "opencv_planar_estimate", "is_estimate": True},
                "width": {"source": "opencv_planar_estimate", "is_estimate": True},
                "height": {"source": "manual", "is_estimate": False},
            },
        )
        self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}/dimensions/verify"
        )
        path = f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}/dimensions"

        response = self.client.patch(path, json={"length": 33.5})

        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        dimensions = updated["dimensions"]
        self.assertEqual(dimensions["length"], 33.5)
        self.assertEqual(dimensions["width"], 24.0)
        self.assertEqual(dimensions["height"], 18.0)
        self.assertEqual(dimensions["axis_provenance"]["length"], {
            "source": "manual", "is_estimate": False
        })
        self.assertEqual(dimensions["axis_provenance"]["width"], {
            "source": "opencv_planar_estimate", "is_estimate": True
        })
        self.assertEqual(dimensions["axis_provenance"]["height"], {
            "source": "manual", "is_estimate": False
        })
        self.assertEqual(dimensions["source"], "mixed")
        self.assertTrue(dimensions["is_estimate"])
        self.assertEqual(dimensions["verification_status"], "pending")
        self.assertEqual(updated["review_status"], carton["review_status"])
        self.assertEqual(updated["original_detection"], carton["original_detection"])

    def test_partial_width_and_height_updates_are_manual(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_id = created["inventory_id"]
        self.put_dimensions(
            inventory_id,
            carton["carton_id"],
            axis_provenance={
                "length": {"source": "opencv_planar_estimate", "is_estimate": True},
                "width": {"source": "opencv_planar_estimate", "is_estimate": True},
                "height": {"source": "manual", "is_estimate": False},
            },
        )
        path = f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}/dimensions"

        response = self.client.patch(path, json={"width": 25, "height": 19})

        self.assertEqual(response.status_code, 200, response.text)
        dimensions = response.json()["dimensions"]
        self.assertEqual(dimensions["width"], 25.0)
        self.assertEqual(dimensions["height"], 19.0)
        self.assertEqual(dimensions["axis_provenance"]["length"]["source"], "opencv_planar_estimate")
        self.assertEqual(dimensions["axis_provenance"]["width"]["source"], "manual")
        self.assertEqual(dimensions["axis_provenance"]["height"]["source"], "manual")
        self.assertEqual(dimensions["verification_status"], "pending")

    def test_verification_preserves_mixed_axis_estimate_provenance(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_id = created["inventory_id"]
        inventory_url = f"/api/v1/inventory/sessions/{inventory_id}"
        self.put_dimensions(
            inventory_id,
            carton["carton_id"],
            axis_provenance={
                "length": {"source": "opencv_planar_estimate", "is_estimate": True},
                "width": {"source": "opencv_planar_estimate", "is_estimate": True},
                "height": {"source": "manual", "is_estimate": False},
            },
        )
        before = self.client.get(inventory_url).json()["cartons"][0]["dimensions"]

        response = self.client.post(
            f"{inventory_url}/cartons/{carton['carton_id']}/dimensions/verify"
        )

        self.assertEqual(response.status_code, 200, response.text)
        after = response.json()["dimensions"]
        self.assertEqual(after["verification_status"], "verified")
        self.assertTrue(after["is_estimate"])
        self.assertEqual(after["source"], "mixed")
        self.assertEqual(after["axis_provenance"], before["axis_provenance"])

    def test_partial_dimension_patch_rejects_empty_or_incomplete_sets(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        path = f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton_id}/dimensions"

        self.assertEqual(self.client.patch(path, json={}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={"length": None}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={"length": 20}).status_code, 409)

    def test_partial_dimension_patch_reopens_confirmed_inventory(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        inventory_url = f"/api/v1/inventory/sessions/{inventory_id}"
        self.make_inventory_confirmable(inventory_id)
        self.assertEqual(self.client.post(f"{inventory_url}/confirm").status_code, 200)
        carton_id = created["cartons"][0]["carton_id"]

        response = self.client.patch(
            f"{inventory_url}/cartons/{carton_id}/dimensions", json={"length": 20}
        )

        self.assertEqual(response.status_code, 200, response.text)
        session = self.client.get(inventory_url).json()
        self.assertEqual(session["status"], "draft")
        self.assertIsNone(session["confirmed_revision"])
        self.assertGreater(session["revision"], 0)

    def test_manual_dimensions_returns_404_for_missing_inventory_or_carton(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        missing_inventory = self.put_dimensions(
            "00000000-0000-0000-0000-000000000001", carton_id
        )
        missing_carton = self.put_dimensions(
            created["inventory_id"], "00000000-0000-0000-0000-000000000001"
        )

        self.assertEqual(missing_inventory.status_code, 404)
        self.assertEqual(missing_carton.status_code, 404)

    def test_manual_dimensions_reject_invalid_values(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        invalid_values = (
            {"length": 0},
            {"width": -1},
            {"height": "NaN"},
            {"length": "Infinity"},
            {"unit": "in"},
            {"depth": 12},
            {"length": 1000.01},
        )

        for invalid in invalid_values:
            with self.subTest(invalid=invalid):
                dimensions = {"length": 32.5, "width": 24, "height": 18, "unit": "cm"}
                dimensions.update(invalid)
                response = self.client.put(
                    f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton_id}/dimensions",
                    json=dimensions,
                )
                self.assertEqual(response.status_code, 422)

    def test_manual_dimensions_update_reopens_confirmed_inventory(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        session_url = f"/api/v1/inventory/sessions/{inventory_id}"
        self.make_inventory_confirmable(inventory_id)
        confirmed = self.client.post(f"{session_url}/confirm")
        carton_id = created["cartons"][0]["carton_id"]

        response = self.put_dimensions(inventory_id, carton_id)

        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(response.status_code, 200, response.text)
        session = self.client.get(session_url).json()
        self.assertEqual(session["status"], "draft")
        self.assertEqual(response.json()["dimensions"]["verification_status"], "pending")

    def test_verify_manual_dimensions_preserves_carton_review_and_detection(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        self.client.post(f"{inventory_url}/cartons/{carton['carton_id']}/verify")
        before_response = self.put_dimensions(created["inventory_id"], carton["carton_id"])
        before = before_response.json()

        response = self.client.post(
            f"{inventory_url}/cartons/{carton['carton_id']}/dimensions/verify"
        )

        self.assertEqual(response.status_code, 200, response.text)
        verified = response.json()
        self.assertEqual(verified["dimensions"]["verification_status"], "verified")
        for field in ("length", "width", "height", "unit", "source", "is_estimate"):
            self.assertEqual(verified["dimensions"][field], before["dimensions"][field])
        for field in (
            "carton_id",
            "source",
            "class_name",
            "confidence",
            "bounding_box",
            "original_detection",
            "review_status",
        ):
            self.assertEqual(verified[field], before[field], field)

    def test_verify_ai_dimensions_keeps_ai_estimate_provenance(self) -> None:
        created = self.create_inventory().json()
        carton = created["cartons"][0]
        inventory_id = created["inventory_id"]
        session = self.client.app.state.inventory_service._sessions[UUID(inventory_id)]
        stored_carton = next(item for item in session.cartons if str(item.carton_id) == carton["carton_id"])
        stored_carton.dimensions = PhysicalDimensions(
            length=45,
            width=30,
            height=22,
            unit="cm",
            source="ai",
            is_estimate=True,
        )
        before = stored_carton.model_copy(deep=True)

        response = self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}/dimensions/verify"
        )

        self.assertEqual(response.status_code, 200, response.text)
        verified = response.json()
        self.assertEqual(verified["dimensions"], {
            "length": 45.0,
            "width": 30.0,
            "height": 22.0,
            "unit": "cm",
            "source": "ai",
            "is_estimate": True,
            "verification_status": "verified",
            "axis_provenance": {
                "length": {"source": "ai", "is_estimate": True},
                "width": {"source": "ai", "is_estimate": True},
                "height": {"source": "ai", "is_estimate": True},
            },
        })
        original_carton = before.model_dump(mode="json")
        for field in (
            "carton_id",
            "source",
            "class_name",
            "confidence",
            "bounding_box",
            "original_detection",
            "review_status",
        ):
            self.assertEqual(verified[field], original_carton[field], field)

    def test_verify_dimensions_rejects_missing_dimensions(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        response = self.client.post(
            f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton_id}/dimensions/verify"
        )

        self.assertEqual(response.status_code, 409)
        self.assertIn("dimensions", response.json()["detail"])

    def test_verify_dimensions_returns_404_for_missing_inventory_or_carton(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        missing_inventory = self.client.post(
            f"/api/v1/inventory/sessions/00000000-0000-0000-0000-000000000001/cartons/{carton_id}/dimensions/verify"
        )
        missing_carton = self.client.post(
            f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/00000000-0000-0000-0000-000000000001/dimensions/verify"
        )

        self.assertEqual(missing_inventory.status_code, 404)
        self.assertEqual(missing_carton.status_code, 404)

    def test_verify_dimensions_reopens_confirmed_inventory(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        inventory_url = f"/api/v1/inventory/sessions/{inventory_id}"
        self.make_inventory_confirmable(inventory_id)
        self.assertEqual(self.client.post(f"{inventory_url}/confirm").status_code, 200)
        carton_id = created["cartons"][0]["carton_id"]

        response = self.client.post(
            f"{inventory_url}/cartons/{carton_id}/dimensions/verify"
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.get(inventory_url).json()["status"], "draft")

    def test_manual_and_edited_boxes_must_fit_image(self) -> None:
        created = self.create_inventory().json()
        session_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        outside_box = {"x1": 10, "y1": 10, "x2": 641, "y2": 100}

        added = self.client.post(f"{session_url}/cartons", json={"bounding_box": outside_box})
        carton_id = created["cartons"][0]["carton_id"]
        edited = self.client.patch(
            f"{session_url}/cartons/{carton_id}",
            json={"bounding_box": outside_box},
        )

        self.assertEqual(added.status_code, 422)
        self.assertEqual(edited.status_code, 422)

    def test_remove_carton_updates_inventory_count(self) -> None:
        created = self.create_inventory().json()
        carton_id = created["cartons"][0]["carton_id"]
        removed = self.client.delete(
            f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton_id}"
        )
        retrieved = self.client.get(f"/api/v1/inventory/sessions/{created['inventory_id']}")

        self.assertEqual(removed.status_code, 204)
        self.assertEqual(retrieved.json()["carton_count"], 1)
        self.assertNotIn(carton_id, [item["carton_id"] for item in retrieved.json()["cartons"]])

    def test_remove_carton_invalidates_verification_only_for_its_source_image(self) -> None:
        batch = self.client.post(
            "/api/v1/inventory/sessions/batch",
            json={
                "images": [
                    {"original_filename": "front.jpg", **source_detection_payload()},
                    {"original_filename": "side.jpg", **source_detection_payload()},
                ]
            },
        )
        self.assertEqual(batch.status_code, 201, batch.text)
        inventory = batch.json()
        image_ids = [image["image_id"] for image in inventory["images"]]
        image_one_cartons = [carton for carton in inventory["cartons"] if carton["source_image_id"] == image_ids[0]]
        image_two_cartons = [carton for carton in inventory["cartons"] if carton["source_image_id"] == image_ids[1]]
        for carton in inventory["cartons"]:
            self.make_carton_confirmable(inventory["inventory_id"], carton["carton_id"])

        removed = self.client.delete(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/cartons/{image_one_cartons[0]['carton_id']}"
        )
        self.assertEqual(removed.status_code, 204)
        refreshed = self.client.get(f"/api/v1/inventory/sessions/{inventory['inventory_id']}").json()
        by_id = {carton["carton_id"]: carton for carton in refreshed["cartons"]}

        remaining_image_one = by_id[image_one_cartons[1]["carton_id"]]
        self.assertEqual(remaining_image_one["review_status"], "pending")
        self.assertEqual(remaining_image_one["dimensions"]["verification_status"], "pending")
        for carton in image_two_cartons:
            self.assertEqual(by_id[carton["carton_id"]]["review_status"], "verified")
            self.assertEqual(by_id[carton["carton_id"]]["dimensions"]["verification_status"], "verified")

    def test_review_only_confirmation_is_rejected_and_strict_requirements_are_enforced(self) -> None:
        created = self.create_inventory().json()
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        first_id, second_id = [carton["carton_id"] for carton in created["cartons"]]

        rejected = self.client.post(f"{inventory_url}/confirm")
        verified = self.client.post(f"{inventory_url}/cartons/{first_id}/verify")
        still_rejected = self.client.post(f"{inventory_url}/confirm")
        self.make_carton_confirmable(created["inventory_id"], first_id)
        self.make_carton_confirmable(created["inventory_id"], second_id)
        confirmed = self.client.post(f"{inventory_url}/confirm")

        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(still_rejected.status_code, 409)
        failures = rejected.json()["detail"]["carton_failures"]
        self.assertEqual(len(failures), 2)
        self.assertIn("carton_review_pending", failures[0]["reasons"])
        self.assertIn("dimensions_missing", failures[0]["reasons"])
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["status"], "confirmed")
        self.assertTrue(all(item["review_status"] == "verified" for item in confirmed.json()["cartons"]))

    def test_confirmation_returns_structured_failures_for_each_requirement(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        inventory_url = f"/api/v1/inventory/sessions/{inventory_id}"
        first, second = created["cartons"]

        self.client.put(
            f"{inventory_url}/cartons/{first['carton_id']}/dimensions",
            json={"length": 1, "width": 2, "height": 3, "unit": "cm"},
        )
        self.client.post(f"{inventory_url}/cartons/{second['carton_id']}/verify")

        response = self.client.post(f"{inventory_url}/confirm")
        failures = response.json()["detail"]["carton_failures"]
        by_id = {failure["carton_id"]: failure["reasons"] for failure in failures}

        self.assertEqual(response.status_code, 409)
        self.assertIn("carton_review_pending", by_id[first["carton_id"]])
        self.assertIn("dimension_verification_pending", by_id[first["carton_id"]])
        self.assertIn("dimensions_missing", by_id[second["carton_id"]])

    def test_confirmation_reports_missing_dimensions_on_one_of_many_cartons(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        base = f"/api/v1/inventory/sessions/{inventory_id}"
        first, second = created["cartons"]
        self.make_carton_confirmable(inventory_id, first["carton_id"])
        self.client.post(f"{base}/cartons/{second['carton_id']}/verify")

        response = self.client.post(f"{base}/confirm")

        self.assertEqual(response.status_code, 409)
        failures = response.json()["detail"]["carton_failures"]
        self.assertEqual([item["carton_id"] for item in failures], [second["carton_id"]])
        self.assertEqual(failures[0]["reasons"], ["dimensions_missing"])

    def test_confirmation_requires_dimension_verification_and_carton_review(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        base = f"/api/v1/inventory/sessions/{inventory_id}"
        carton = created["cartons"][0]
        self.put_dimensions(inventory_id, carton["carton_id"])
        self.client.post(f"{base}/cartons/{carton['carton_id']}/verify")

        pending_dimensions = self.client.post(f"{base}/confirm")
        self.assertEqual(pending_dimensions.status_code, 409)
        self.assertIn(
            "dimension_verification_pending",
            pending_dimensions.json()["detail"]["carton_failures"][0]["reasons"],
        )

        self.client.post(f"{base}/cartons/{carton['carton_id']}/dimensions/verify")
        self.client.patch(f"{base}/cartons/{carton['carton_id']}", json={"class_name": "Carton"})
        pending_review = self.client.post(f"{base}/confirm")
        self.assertEqual(pending_review.status_code, 409)
        self.assertEqual(
            pending_review.json()["detail"]["carton_failures"][0]["reasons"],
            ["carton_review_pending"],
        )

    def test_confirmation_preserves_mixed_axis_provenance(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        carton = created["cartons"][0]
        mixed = {
            "length": {"source": "opencv_planar_estimate", "is_estimate": True},
            "width": {"source": "opencv_planar_estimate", "is_estimate": True},
            "height": {"source": "manual", "is_estimate": False},
        }
        self.make_carton_confirmable(inventory_id, carton["carton_id"], provenance=mixed)
        other_cartons = [item for item in created["cartons"] if item["carton_id"] != carton["carton_id"]]
        for other in other_cartons:
            self.make_carton_confirmable(inventory_id, other["carton_id"])

        response = self.client.post(f"/api/v1/inventory/sessions/{inventory_id}/confirm")

        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["cartons"][0]["dimensions"]
        self.assertEqual(saved["source"], "mixed")
        self.assertEqual(saved["axis_provenance"], mixed)

    def test_missing_already_confirmed_and_empty_inventory_confirmation_policy(self) -> None:
        missing = self.client.post("/api/v1/inventory/sessions/00000000-0000-0000-0000-000000000001/confirm")
        self.assertEqual(missing.status_code, 404)

        created = self.create_inventory().json()
        self.make_inventory_confirmable(created["inventory_id"])
        path = f"/api/v1/inventory/sessions/{created['inventory_id']}/confirm"
        self.assertEqual(self.client.post(path).status_code, 200)
        self.assertEqual(self.client.post(path).status_code, 409)

        empty_body = source_detection_payload()
        empty_body["source_detection"]["detections"] = []
        empty_body["source_detection"]["total_carton_detections"] = 0
        empty = self.create_inventory(empty_body)
        self.assertEqual(empty.status_code, 201, empty.text)
        empty_confirmed = self.client.post(
            f"/api/v1/inventory/sessions/{empty.json()['inventory_id']}/confirm"
        )
        self.assertEqual(empty_confirmed.status_code, 200, empty_confirmed.text)

    def test_editing_a_verified_carton_returns_it_to_pending(self) -> None:
        created = self.create_inventory().json()
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        carton = created["cartons"][0]
        verified = self.client.post(f"{inventory_url}/cartons/{carton['carton_id']}/verify")
        updated = self.client.patch(
            f"{inventory_url}/cartons/{carton['carton_id']}",
            json={"class_name": "Carton"},
        )

        self.assertEqual(verified.status_code, 200)
        changed = next(item for item in updated.json()["cartons"] if item["carton_id"] == carton["carton_id"])
        self.assertEqual(changed["review_status"], "pending")

    def test_confirmed_inventory_can_be_modified_and_reconfirmation_is_required(self) -> None:
        created = self.create_inventory().json()
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        self.make_inventory_confirmable(created["inventory_id"])
        self.assertEqual(self.client.post(f"{inventory_url}/confirm").status_code, 200)

        added = self.client.post(f"{inventory_url}/cartons", json={"class_name": "Carton"})
        edited = self.client.patch(
            f"{inventory_url}/cartons/{created['cartons'][0]['carton_id']}",
            json={"class_name": "Carton"},
        )
        reverified = self.client.post(
            f"{inventory_url}/cartons/{created['cartons'][0]['carton_id']}/verify"
        )
        removed = self.client.delete(
            f"{inventory_url}/cartons/{created['cartons'][0]['carton_id']}"
        )

        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(reverified.status_code, 200, reverified.text)
        self.assertEqual(removed.status_code, 204, removed.text)
        session = self.client.get(inventory_url).json()
        self.assertEqual(session["status"], "draft")
        self.assertTrue(all(carton["review_status"] == "pending" for carton in session["cartons"]))
        reconfirm = self.client.post(f"{inventory_url}/confirm")
        self.assertEqual(reconfirm.status_code, 409)

    def test_failed_confirmed_inventory_mutation_rolls_back_without_reopening(self) -> None:
        created = self.create_inventory().json()
        inventory_id = created["inventory_id"]
        inventory_url = f"/api/v1/inventory/sessions/{inventory_id}"
        self.make_inventory_confirmable(inventory_id)
        self.assertEqual(self.client.post(f"{inventory_url}/confirm").status_code, 200)
        before = self.client.get(inventory_url).json()

        failed = self.client.post(
            f"{inventory_url}/cartons",
            json={"class_name": "Carton", "bounding_box": {"x1": 1, "y1": 1, "x2": 9999, "y2": 9999}},
        )
        after = self.client.get(inventory_url).json()

        self.assertIn(failed.status_code, (400, 422))
        self.assertEqual(after["status"], "confirmed")
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["carton_count"], before["carton_count"])

    def test_unknown_carton_cannot_be_edited_or_removed(self) -> None:
        created = self.create_inventory().json()
        inventory_url = f"/api/v1/inventory/sessions/{created['inventory_id']}"
        unknown_id = "00000000-0000-0000-0000-000000000001"

        edited = self.client.patch(f"{inventory_url}/cartons/{unknown_id}", json={"class_name": "Carton"})
        removed = self.client.delete(f"{inventory_url}/cartons/{unknown_id}")

        self.assertEqual(edited.status_code, 404)
        self.assertEqual(removed.status_code, 404)


if __name__ == "__main__":
    unittest.main()

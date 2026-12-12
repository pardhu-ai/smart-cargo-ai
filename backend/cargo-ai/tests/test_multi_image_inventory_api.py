"""API contract tests for multi-image inventory routes."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app
from inventory.service import InventoryService


def image_payload(filename: str, width: int, height: int, boxes: list[dict[str, float]]):
    return {
        "original_filename": filename,
        "source_detection": {
            "model_name": "yolo26n",
            "image_width": width,
            "image_height": height,
            "total_carton_detections": len(boxes),
            "detections": [
                {"class_name": "Carton", "confidence": 0.91, "bounding_box": box}
                for box in boxes
            ],
            "inference_time_ms": 12.5,
        },
    }


def batch_payload():
    return {
        "images": [
            image_payload("front.jpg", 640, 480, [
                {"x1": 10, "y1": 20, "x2": 100, "y2": 120},
            ]),
            image_payload("side.png", 900, 700, [
                {"x1": 100, "y1": 120, "x2": 300, "y2": 400},
                {"x1": 400, "y1": 200, "x2": 800, "y2": 650},
            ]),
        ]
    }


class MultiImageInventoryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groq_service = SimpleNamespace(
            is_configured=True, analyze=AsyncMock(return_value={}), close=AsyncMock()
        )
        cls.groq_factory_patch = patch(
            "app.main.GroqVisionService.from_environment", return_value=cls.groq_service
        )
        cls.groq_factory_patch.start()
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        cls.groq_factory_patch.stop()

    def setUp(self):
        self.client.app.state.inventory_service = InventoryService()

    def create_batch(self):
        response = self.client.post("/api/v1/inventory/sessions/batch", json=batch_payload())
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_batch_create_links_cartons_to_correct_images_and_preserves_aliases(self):
        inventory = self.create_batch()
        first, second = inventory["images"]

        self.assertEqual(inventory["image_count"], 2)
        self.assertEqual(inventory["carton_count"], 3)
        self.assertEqual([image["carton_count"] for image in inventory["images"]], [1, 2])
        self.assertEqual(inventory["primary_image_id"], first["image_id"])
        self.assertEqual(
            (inventory["image_width"], inventory["image_height"], inventory["model_name"]),
            (first["image_width"], first["image_height"], first["model_name"]),
        )
        self.assertEqual(
            [carton["source_image_id"] for carton in inventory["cartons"]],
            [first["image_id"], second["image_id"], second["image_id"]],
        )

    def test_batch_rejects_empty_or_invalid_images_and_carton_total_limit(self):
        empty = self.client.post("/api/v1/inventory/sessions/batch", json={"images": []})
        invalid = batch_payload()
        invalid["images"][0]["source_detection"]["image_width"] = 7000
        invalid["images"][0]["source_detection"]["image_height"] = 7000
        too_large = self.client.post("/api/v1/inventory/sessions/batch", json=invalid)
        self.assertEqual(empty.status_code, 422)
        self.assertEqual(too_large.status_code, 422)

        boxes = [{"x1": 1, "y1": 1, "x2": 10, "y2": 10}] * 250
        capped = {
            "images": [
                image_payload("a.jpg", 640, 480, boxes),
                image_payload("b.jpg", 640, 480, boxes),
                image_payload("c.jpg", 640, 480, [{"x1": 1, "y1": 1, "x2": 10, "y2": 10}]),
            ]
        }
        response = self.client.post("/api/v1/inventory/sessions/batch", json=capped)
        self.assertEqual(response.status_code, 422)

        too_many_images = {"images": [image_payload(f"{index}.jpg", 10, 10, []) for index in range(51)]}
        too_many_response = self.client.post(
            "/api/v1/inventory/sessions/batch", json=too_many_images
        )
        self.assertEqual(too_many_response.status_code, 422)

    def test_add_image_and_get_return_derived_counts(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        added = self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/images",
            json=image_payload("top.webp", 1024, 768, [
                {"x1": 20, "y1": 20, "x2": 120, "y2": 120},
            ]),
        )
        fetched = self.client.get(f"/api/v1/inventory/sessions/{inventory_id}")

        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(fetched.status_code, 200)
        body = fetched.json()
        self.assertEqual(body["image_count"], 3)
        self.assertEqual(body["carton_count"], 4)
        self.assertEqual(body["images"][2]["carton_count"], 1)
        self.assertEqual(body["cartons"][-1]["source_image_id"], body["images"][2]["image_id"])

    def test_image_metadata_edit_is_limited_to_filename(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        image_id = inventory["images"][0]["image_id"]
        path = f"/api/v1/inventory/sessions/{inventory_id}/images/{image_id}"

        updated = self.client.patch(path, json={"original_filename": "renamed.jpg"})
        forbidden = self.client.patch(path, json={"image_width": 1})
        empty = self.client.patch(path, json={})

        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["images"][0]["original_filename"], "renamed.jpg")
        self.assertEqual(updated.json()["images"][0]["image_width"], 640)
        self.assertEqual(forbidden.status_code, 422)
        self.assertEqual(empty.status_code, 422)

    def test_image_delete_is_blocked_with_carton_ids_unless_cascade_is_explicit(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        image = inventory["images"][0]
        path = f"/api/v1/inventory/sessions/{inventory_id}/images/{image['image_id']}"

        blocked = self.client.delete(path)
        unchanged = self.client.get(f"/api/v1/inventory/sessions/{inventory_id}").json()

        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["detail"]["carton_ids"], [
            inventory["cartons"][0]["carton_id"]
        ])
        self.assertEqual(unchanged["image_count"], 2)
        self.assertEqual(unchanged["carton_count"], 3)

        deleted = self.client.delete(f"{path}?delete_cartons=true")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        result = deleted.json()
        self.assertEqual(result["deleted_image_id"], image["image_id"])
        self.assertEqual(result["deleted_carton_ids"], [inventory["cartons"][0]["carton_id"]])
        self.assertEqual(result["inventory"]["image_count"], 1)
        self.assertEqual(result["inventory"]["carton_count"], 2)
        self.assertEqual(result["inventory"]["primary_image_id"], inventory["images"][1]["image_id"])
        self.assertEqual(result["inventory"]["image_width"], 900)

    def test_delete_primary_without_cartons_selects_remaining_primary(self):
        payload = {"images": [
            image_payload("empty.jpg", 640, 480, []),
            image_payload("with-carton.jpg", 900, 700, [
                {"x1": 100, "y1": 100, "x2": 200, "y2": 200}
            ]),
        ]}
        inventory = self.client.post("/api/v1/inventory/sessions/batch", json=payload).json()
        deleted = self.client.delete(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/images/{inventory['primary_image_id']}"
        )

        self.assertEqual(deleted.status_code, 200, deleted.text)
        remaining = deleted.json()["inventory"]
        self.assertEqual(remaining["primary_image_id"], inventory["images"][1]["image_id"])
        self.assertEqual((remaining["image_width"], remaining["image_height"]), (900, 700))
        self.assertEqual(remaining["cartons"][0]["source_image_id"], remaining["primary_image_id"])

    def test_manual_carton_can_be_added_to_selected_image_and_box_uses_its_dimensions(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        first, second = inventory["images"]
        add_path = f"/api/v1/inventory/sessions/{inventory_id}/images/{second['image_id']}/cartons"

        added = self.client.post(add_path, json={
            "class_name": "Missed carton",
            "bounding_box": {"x1": 700, "y1": 500, "x2": 850, "y2": 650},
        })
        bad_bounds = self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/images/{first['image_id']}/cartons",
            json={"bounding_box": {"x1": 700, "y1": 500, "x2": 850, "y2": 650}},
        )

        self.assertEqual(added.status_code, 201, added.text)
        manual = added.json()["cartons"][-1]
        self.assertEqual(manual["source_image_id"], second["image_id"])
        self.assertEqual(manual["source"], "manual")
        self.assertIsNone(manual["confidence"])
        self.assertEqual(added.json()["images"][1]["carton_count"], 3)
        self.assertEqual(bad_bounds.status_code, 422)

    def test_legacy_manual_carton_route_defaults_to_primary_image(self):
        inventory = self.create_batch()
        response = self.client.post(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/cartons",
            json={"class_name": "Legacy route carton"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        carton = response.json()["cartons"][-1]
        self.assertEqual(carton["source_image_id"], inventory["primary_image_id"])
        self.assertIsNone(carton["confidence"])

    def test_routes_reject_missing_records_and_mutations_after_confirmation(self):
        missing_inventory = "00000000-0000-0000-0000-000000000001"
        missing_image = "00000000-0000-0000-0000-000000000002"
        self.assertEqual(self.client.post(
            f"/api/v1/inventory/sessions/{missing_inventory}/images",
            json=image_payload("x.jpg", 10, 10, []),
        ).status_code, 404)

        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        self.assertEqual(self.client.patch(
            f"/api/v1/inventory/sessions/{inventory_id}/images/{missing_image}",
            json={"original_filename": "x.jpg"},
        ).status_code, 404)

        # Confirmability checks are intentionally unchanged; a zero-carton image
        # session is confirmable under the existing empty-inventory policy.
        empty = self.client.post("/api/v1/inventory/sessions/batch", json={
            "images": [image_payload("empty.jpg", 10, 10, [])]
        }).json()
        self.assertEqual(self.client.post(
            f"/api/v1/inventory/sessions/{empty['inventory_id']}/confirm"
        ).status_code, 200)
        confirmed_path = f"/api/v1/inventory/sessions/{empty['inventory_id']}/images/{empty['images'][0]['image_id']}"
        self.assertEqual(self.client.patch(
            confirmed_path, json={"original_filename": "changed.jpg"}
        ).status_code, 409)
        deleted = self.client.delete(confirmed_path)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["inventory"]["status"], "draft")
        self.assertEqual(self.client.post(
            f"/api/v1/inventory/sessions/{empty['inventory_id']}/images",
            json=image_payload("later.jpg", 10, 10, []),
        ).status_code, 201)
        self.assertEqual(self.client.post(
            f"{confirmed_path}/cartons", json={"class_name": "blocked"}
        ).status_code, 404)

    def test_single_image_and_existing_dimension_review_routes_still_work(self):
        legacy = self.client.post("/api/v1/inventory/sessions", json={
            "source_detection": batch_payload()["images"][0]["source_detection"]
        })
        self.assertEqual(legacy.status_code, 201, legacy.text)
        created = legacy.json()
        carton = created["cartons"][0]
        base = f"/api/v1/inventory/sessions/{created['inventory_id']}/cartons/{carton['carton_id']}"
        dimensions = self.client.put(
            f"{base}/dimensions", json={"length": 10, "width": 8, "height": 6}
        )
        verified = self.client.post(f"{base}/dimensions/verify")
        review = self.client.post(f"{base}/verify")

        self.assertEqual(created["image_count"], 1)
        self.assertEqual(created["cartons"][0]["source_image_id"], created["images"][0]["image_id"])
        self.assertEqual(dimensions.status_code, 200)
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(review.status_code, 200)

    def test_editing_one_confirmed_image_preserves_other_image_verification(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        image_ids = [image["image_id"] for image in inventory["images"]]
        for carton in inventory["cartons"]:
            base = f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}"
            self.assertEqual(self.client.put(
                f"{base}/dimensions", json={"length": 20, "width": 15, "height": 10}
            ).status_code, 200)
            self.assertEqual(self.client.post(f"{base}/dimensions/verify").status_code, 200)
            self.assertEqual(self.client.post(f"{base}/verify").status_code, 200)
        self.assertEqual(self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/confirm"
        ).status_code, 200)

        affected = next(carton for carton in inventory["cartons"] if carton["source_image_id"] == image_ids[0])
        edited = self.client.patch(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{affected['carton_id']}",
            json={"class_name": "Corrected carton"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        refreshed = self.client.get(f"/api/v1/inventory/sessions/{inventory_id}").json()
        self.assertEqual(refreshed["status"], "draft")
        by_id = {carton["carton_id"]: carton for carton in refreshed["cartons"]}
        self.assertEqual(by_id[affected["carton_id"]]["review_status"], "pending")
        for carton in refreshed["cartons"]:
            if carton["source_image_id"] != image_ids[0]:
                self.assertEqual(carton["review_status"], "verified")
                self.assertEqual(carton["dimensions"]["verification_status"], "verified")

    def test_adding_image_to_confirmed_inventory_reopens_without_invalidating_existing_cartons(self):
        inventory = self.create_batch()
        inventory_id = inventory["inventory_id"]
        for carton in inventory["cartons"]:
            base = f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton['carton_id']}"
            self.client.put(f"{base}/dimensions", json={"length": 20, "width": 15, "height": 10})
            self.client.post(f"{base}/dimensions/verify")
            self.client.post(f"{base}/verify")
        self.assertEqual(self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/confirm"
        ).status_code, 200)

        added = self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/images",
            json=image_payload("additional.jpg", 320, 240, [
                {"x1": 10, "y1": 10, "x2": 100, "y2": 100}
            ]),
        )
        self.assertEqual(added.status_code, 201, added.text)
        refreshed = added.json()
        self.assertEqual(refreshed["status"], "draft")
        existing = refreshed["cartons"][:-1]
        self.assertTrue(all(carton["review_status"] == "verified" for carton in existing))
        self.assertTrue(all(
            carton["dimensions"]["verification_status"] == "verified" for carton in existing
        ))
        self.assertEqual(refreshed["cartons"][-1]["review_status"], "pending")
        self.assertIsNone(refreshed["cartons"][-1]["dimensions"])


if __name__ == "__main__":
    unittest.main()

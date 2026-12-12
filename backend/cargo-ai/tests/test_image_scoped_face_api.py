"""Image-scoped face suggestion and measurement API tests."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.main import app
from inventory.measurement import PlanarMeasurementResult
from inventory.service import InventoryService


def encoded_image(width, height):
    image = np.full((height, width, 3), 235, dtype=np.uint8)
    ok, encoded = cv2.imencode(".jpg", image)
    if not ok:
        raise AssertionError("Could not encode image")
    return encoded.tobytes()


def detection(width, height, box):
    return {
        "model_name": "yolo26n",
        "image_width": width,
        "image_height": height,
        "total_carton_detections": 1,
        "detections": [{"class_name": "Carton", "confidence": 0.92, "bounding_box": box}],
        "inference_time_ms": 8.2,
    }


def multi_image_payload():
    return {"images": [
        {
            "original_filename": "wide.jpg",
            "source_detection": detection(500, 400, {"x1": 10, "y1": 10, "x2": 490, "y2": 390}),
        },
        {
            "original_filename": "small.jpg",
            "source_detection": detection(300, 200, {"x1": 10, "y1": 10, "x2": 290, "y2": 190}),
        },
    ]}


def groq_suggestions():
    return {
        "face_candidates": [{
            "face_type": "front",
            "corners_normalized": [
                {"x": 0.2, "y": 0.2}, {"x": 0.6, "y": 0.2},
                {"x": 0.6, "y": 0.6}, {"x": 0.2, "y": 0.6},
            ],
            "confidence": "medium",
            "explanation": "Four face corners appear visible.",
            "uncertainty_flags": [],
        }],
        "reference_candidates": [],
        "limitations": [],
    }


def calibration():
    return {
        "reference_width_cm": 10,
        "reference_height_cm": 8,
        "corners_px": [
            {"x": 20, "y": 20}, {"x": 120, "y": 20},
            {"x": 120, "y": 100}, {"x": 20, "y": 100},
        ],
        "coplanar_with_carton_face": True,
    }


def face():
    return {"corners_px": [
        {"x": 150, "y": 50}, {"x": 250, "y": 50},
        {"x": 250, "y": 130}, {"x": 150, "y": 130},
    ]}


class ImageScopedFaceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groq_factory = patch(
            "app.main.GroqVisionService.from_environment",
            return_value=SimpleNamespace(is_configured=True, close=AsyncMock()),
        )
        cls.groq_factory.start()
        cls.client_context = TestClient(app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        cls.groq_factory.stop()

    def setUp(self):
        self.client.app.state.inventory_service = InventoryService()
        self.groq = SimpleNamespace(
            is_configured=True,
            suggest_faces=AsyncMock(return_value=groq_suggestions()),
        )
        self.client.app.state.groq_vision_service = self.groq

    def create_multi(self):
        response = self.client.post("/api/v1/inventory/sessions/batch", json=multi_image_payload())
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        return body, body["cartons"]

    def suggest(self, inventory_id, image_id, carton_id, *, dimensions=None):
        width, height = dimensions or (300, 200)
        return self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/faces/suggest",
            files={"file": ("image.jpg", encoded_image(width, height), "image/jpeg")},
        )

    def measure(self, inventory_id, image_id, carton_id, *, dimensions=None, user_confirmed=True, carton_face=None):
        width, height = dimensions or (300, 200)
        return self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/dimensions/measure-face",
            files={
                "file": ("image.jpg", encoded_image(width, height), "image/jpeg"),
                "calibration": (None, json.dumps(calibration())),
                "carton_face": (None, json.dumps(carton_face or face())),
                "user_confirmed": (None, str(user_confirmed).lower()),
            },
        )

    def test_suggestions_work_for_multiple_images_and_return_image_id(self):
        inventory, cartons = self.create_multi()
        responses = [
            self.suggest(inventory["inventory_id"], inventory["images"][index]["image_id"], cartons[index]["carton_id"], dimensions=dimensions)
            for index, dimensions in enumerate(((500, 400), (300, 200)))
        ]

        self.assertTrue(all(response.status_code == 200 for response in responses), [r.text for r in responses])
        for index, response in enumerate(responses):
            body = response.json()
            self.assertEqual(body["image_id"], inventory["images"][index]["image_id"])
            self.assertEqual(body["carton_id"], cartons[index]["carton_id"])
            self.assertTrue(body["user_confirmation_required"])
            self.assertFalse(body["face_candidates"][0]["verified"])
        self.assertEqual(self.groq.suggest_faces.await_count, 2)
        self.assertEqual(self.groq.suggest_faces.await_args_list[1].kwargs["image_width"], 300)

    def test_measurement_uses_requested_source_image_and_does_not_save_dimensions(self):
        inventory, cartons = self.create_multi()
        second_image = inventory["images"][1]
        expected = PlanarMeasurementResult(
            status="estimated", face_width_cm=12.0, face_height_cm=8.0,
            third_dimension_cm=None, third_dimension_status="unresolved",
            is_estimate=True, reason_code=None, uncertainty="Planar estimate only.",
        )
        with patch("inventory.router.estimate_planar_face_dimensions", return_value=expected) as engine:
            response = self.measure(
                inventory["inventory_id"], second_image["image_id"], cartons[1]["carton_id"]
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["image_id"], second_image["image_id"])
        self.assertEqual(body["status"], "face_measured")
        self.assertEqual(body["face_measurement"]["dimension_1"], 12.0)
        self.assertTrue(body["face_measurement"]["is_estimate"])
        self.assertTrue(body["unresolved_dimension"])
        self.assertIsNone(self.client.get(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}"
        ).json()["cartons"][1]["dimensions"])
        args = engine.call_args.args
        self.assertEqual(args[0].shape[:2], (200, 300))

    def test_insufficient_measurement_is_scoped_and_has_no_numeric_estimates(self):
        inventory, cartons = self.create_multi()
        image = inventory["images"][1]
        insufficient = PlanarMeasurementResult(
            status="insufficient_information", face_width_cm=None, face_height_cm=None,
            third_dimension_cm=None, third_dimension_status="unresolved", is_estimate=False,
            reason_code="invalid_geometry", uncertainty="Insufficient geometry.",
        )
        with patch("inventory.router.estimate_planar_face_dimensions", return_value=insufficient):
            response = self.measure(
                inventory["inventory_id"], image["image_id"], cartons[1]["carton_id"]
            )
        body = response.json()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(body["status"], "insufficient_information")
        self.assertEqual(body["image_id"], image["image_id"])
        self.assertIsNone(body["face_measurement"])
        self.assertTrue(body["unresolved_dimension"])

    def test_carton_cannot_be_used_with_another_image(self):
        inventory, cartons = self.create_multi()
        wrong_image_id = inventory["images"][0]["image_id"]
        response = self.suggest(
            inventory["inventory_id"], wrong_image_id, cartons[1]["carton_id"], dimensions=(500, 400)
        )
        measure = self.measure(
            inventory["inventory_id"], wrong_image_id, cartons[1]["carton_id"], dimensions=(500, 400)
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(measure.status_code, 409)
        self.assertIn("not associated", response.json()["detail"])

    def test_requested_image_dimensions_must_match_upload(self):
        inventory, cartons = self.create_multi()
        image = inventory["images"][1]
        suggest = self.suggest(
            inventory["inventory_id"], image["image_id"], cartons[1]["carton_id"], dimensions=(500, 400)
        )
        measure = self.measure(
            inventory["inventory_id"], image["image_id"], cartons[1]["carton_id"], dimensions=(500, 400)
        )
        self.assertEqual(suggest.status_code, 409)
        self.assertEqual(measure.status_code, 409)
        self.groq.suggest_faces.assert_not_awaited()

    def test_missing_image_and_carton_are_404(self):
        inventory, cartons = self.create_multi()
        missing = "00000000-0000-0000-0000-000000000009"
        absent_image = self.suggest(inventory["inventory_id"], missing, cartons[0]["carton_id"], dimensions=(500, 400))
        absent_carton = self.suggest(
            inventory["inventory_id"], inventory["images"][0]["image_id"], missing, dimensions=(500, 400)
        )
        self.assertEqual(absent_image.status_code, 404)
        self.assertEqual(absent_carton.status_code, 404)

    def test_invalid_face_bounds_and_unconfirmed_input_are_rejected(self):
        inventory, cartons = self.create_multi()
        image = inventory["images"][1]
        outside_face = {"corners_px": [
            {"x": 200, "y": 50}, {"x": 299, "y": 50},
            {"x": 299, "y": 130}, {"x": 200, "y": 130},
        ]}
        outside = self.measure(
            inventory["inventory_id"], image["image_id"], cartons[1]["carton_id"], carton_face=outside_face
        )
        unconfirmed = self.measure(
            inventory["inventory_id"], image["image_id"], cartons[1]["carton_id"], user_confirmed=False
        )
        self.assertEqual(outside.status_code, 422)
        self.assertEqual(unconfirmed.status_code, 409)

    def test_legacy_routes_resolve_the_cartons_own_image(self):
        inventory, cartons = self.create_multi()
        legacy_suggest = self.client.post(
            f"/api/v1/inventory/sessions/{inventory['inventory_id']}/cartons/{cartons[1]['carton_id']}/faces/suggest",
            files={"file": ("small.jpg", encoded_image(300, 200), "image/jpeg")},
        )
        expected = PlanarMeasurementResult(
            status="insufficient_information", face_width_cm=None, face_height_cm=None,
            third_dimension_cm=None, third_dimension_status="unresolved", is_estimate=False,
            reason_code="invalid_geometry", uncertainty="Not enough information.",
        )
        with patch("inventory.router.estimate_planar_face_dimensions", return_value=expected):
            legacy_measure = self.client.post(
                f"/api/v1/inventory/sessions/{inventory['inventory_id']}/cartons/{cartons[1]['carton_id']}/dimensions/measure-face",
                files={
                    "file": ("small.jpg", encoded_image(300, 200), "image/jpeg"),
                    "calibration": (None, json.dumps(calibration())),
                    "carton_face": (None, json.dumps(face())),
                    "user_confirmed": (None, "true"),
                },
            )
        self.assertEqual(legacy_suggest.status_code, 200, legacy_suggest.text)
        self.assertNotIn("image_id", legacy_suggest.json())
        self.assertEqual(legacy_measure.status_code, 200, legacy_measure.text)
        self.assertNotIn("image_id", legacy_measure.json())
        self.assertEqual(legacy_measure.json()["status"], "insufficient_information")


if __name__ == "__main__":
    unittest.main()

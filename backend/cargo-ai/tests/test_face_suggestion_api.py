"""Mocked integration tests for Groq-assisted face and marker suggestions."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from analysis.groq_service import GroqVisionRequestFailed, GroqVisionUnavailable
from app.main import app
from inventory.service import InventoryService


WIDTH = 500
HEIGHT = 400


def image_bytes(width=WIDTH, height=HEIGHT):
    ok, encoded = cv2.imencode(".jpg", np.full((height, width, 3), 220, dtype=np.uint8))
    if not ok:
        raise AssertionError("Could not encode test image")
    return encoded.tobytes()


def normalized(points):
    return [{"x": x / (WIDTH - 1), "y": y / (HEIGHT - 1)} for x, y in points]


def suggestions_payload():
    return {
        "face_candidates": [
            {
                "face_type": "front",
                "corners_normalized": normalized([(200, 50), (300, 50), (300, 130), (200, 130)]),
                "confidence": "high",
                "explanation": "Four front edges are visible.",
                "uncertainty_flags": [],
            },
            {
                "face_type": "side",
                "corners_normalized": None,
                "confidence": "low",
                "explanation": "The far edge is occluded.",
                "uncertainty_flags": ["partial_occlusion", "ambiguous_face"],
            },
        ],
        "reference_candidates": [
            {
                "marker_type": "printed label",
                "visible_text": "50 mm",
                "corners_normalized": normalized([(30, 200), (110, 200), (110, 250), (30, 250)]),
                "confidence": "medium",
                "explanation": "A rectangular printed marking is visible.",
                "uncertainty_flags": [],
            }
        ],
        "limitations": ["Image contains mild perspective distortion."],
    }


class FaceSuggestionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groq_factory_patch = patch(
            "app.main.GroqVisionService.from_environment",
            return_value=SimpleNamespace(is_configured=True, close=AsyncMock()),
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
        self.groq = SimpleNamespace(is_configured=True, suggest_faces=AsyncMock(return_value=suggestions_payload()))
        self.client.app.state.groq_vision_service = self.groq

    def create_inventory(self, *, box=None):
        box = box or {"x1": 10, "y1": 10, "x2": 490, "y2": 390}
        result = self.client.post(
            "/api/v1/inventory/sessions",
            json={
                "source_detection": {
                    "model_name": "yolo26n",
                    "image_width": WIDTH,
                    "image_height": HEIGHT,
                    "total_carton_detections": 1,
                    "detections": [{"class_name": "Carton", "confidence": 0.9, "bounding_box": box}],
                }
            },
        )
        self.assertEqual(result.status_code, 201, result.text)
        body = result.json()
        return body, body["cartons"][0]

    def suggest(self, inventory_id, carton_id, *, image=None):
        return self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/faces/suggest",
            files={"file": ("cargo.jpg", image if image is not None else image_bytes(), "image/jpeg")},
        )

    def test_valid_multiple_faces_ambiguous_null_corners_and_reference_marker(self):
        session, carton = self.create_inventory()
        response = self.suggest(session["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "suggestions_ready")
        self.assertEqual(body["carton_id"], carton["carton_id"])
        self.assertEqual((body["image_width"], body["image_height"]), (WIDTH, HEIGHT))
        self.assertTrue(body["user_confirmation_required"])
        self.assertEqual(len(body["face_candidates"]), 2)
        self.assertEqual(body["face_candidates"][0]["corners_px"][0], {"x": 200.0, "y": 50.0})
        self.assertFalse(body["face_candidates"][0]["verified"])
        self.assertIsNone(body["face_candidates"][1]["corners_px"])
        self.assertIn("partial_occlusion", body["face_candidates"][1]["uncertainty_flags"])
        marker = body["reference_candidates"][0]
        self.assertEqual(marker["visible_text"], "50 mm")
        self.assertFalse(marker["verified"])
        self.assertNotIn("physical_size_cm", marker)

        self.groq.suggest_faces.assert_awaited_once()
        args, kwargs = self.groq.suggest_faces.await_args
        self.assertEqual(args[0].shape[:2], (HEIGHT, WIDTH))
        self.assertLess(args[1].shape[0], HEIGHT)
        self.assertEqual(kwargs["image_width"], WIDTH)
        self.assertEqual(kwargs["crop_bounds"]["x1"], 10)

    def test_face_candidates_outside_carton_box_are_returned_without_geometry(self):
        session, carton = self.create_inventory(box={"x1": 180, "y1": 30, "x2": 320, "y2": 150})
        payload = suggestions_payload()
        payload["face_candidates"][1]["corners_normalized"] = normalized(
            [(400, 50), (450, 50), (450, 100), (400, 100)]
        )
        self.groq.suggest_faces.return_value = payload
        response = self.suggest(session["inventory_id"], carton["carton_id"])

        body = response.json()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(body["face_candidates"][1]["corners_px"])
        self.assertIn("outside_carton_box", body["face_candidates"][1]["uncertainty_flags"])
        self.assertTrue(any("withheld" in item for item in body["limitations"]))

    def test_invalid_normalized_coordinates_are_rejected_safely(self):
        session, carton = self.create_inventory()
        payload = suggestions_payload()
        payload["face_candidates"][0]["corners_normalized"][0]["x"] = 1.01
        self.groq.suggest_faces.return_value = payload

        response = self.suggest(session["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 502)
        self.assertNotIn("1.01", response.text)

    def test_invalid_corner_order_is_withheld(self):
        session, carton = self.create_inventory()
        payload = suggestions_payload()
        payload["face_candidates"][0]["corners_normalized"] = normalized(
            [(200, 50), (200, 130), (300, 130), (300, 50)]
        )
        self.groq.suggest_faces.return_value = payload

        response = self.suggest(session["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        candidate = response.json()["face_candidates"][0]
        self.assertIsNone(candidate["corners_px"])
        self.assertIn("invalid_corner_geometry", candidate["uncertainty_flags"])

    def test_missing_inventory_and_carton(self):
        missing = "00000000-0000-0000-0000-000000000001"
        self.assertEqual(self.suggest(missing, missing).status_code, 404)
        session, _ = self.create_inventory()
        self.assertEqual(self.suggest(session["inventory_id"], missing).status_code, 404)

    def test_confirmed_inventory_is_rejected(self):
        session, carton = self.create_inventory()
        base = f"/api/v1/inventory/sessions/{session['inventory_id']}"
        self.client.put(
            f"{base}/cartons/{carton['carton_id']}/dimensions",
            json={"length": 10, "width": 10, "height": 10, "unit": "cm"},
        )
        self.client.post(f"{base}/cartons/{carton['carton_id']}/dimensions/verify")
        self.client.post(f"{base}/cartons/{carton['carton_id']}/verify")
        self.client.post(f"{base}/confirm")
        self.assertEqual(self.suggest(session["inventory_id"], carton["carton_id"]).status_code, 409)

    def test_manual_carton_is_rejected(self):
        session, _ = self.create_inventory()
        added = self.client.post(
            f"/api/v1/inventory/sessions/{session['inventory_id']}/cartons", json={"class_name": "Manual"}
        ).json()
        carton = added["cartons"][-1]
        self.assertEqual(self.suggest(session["inventory_id"], carton["carton_id"]).status_code, 409)

    def test_invalid_image_and_image_dimension_mismatch(self):
        session, carton = self.create_inventory()
        invalid = self.suggest(session["inventory_id"], carton["carton_id"], image=b"bad image")
        self.assertEqual(invalid.status_code, 400)
        mismatch = self.suggest(session["inventory_id"], carton["carton_id"], image=image_bytes(250, 200))
        self.assertEqual(mismatch.status_code, 409)
        self.groq.suggest_faces.assert_not_awaited()

    def test_groq_disabled_unavailable_and_provider_failure(self):
        session, carton = self.create_inventory()
        self.groq.is_configured = False
        self.assertEqual(self.suggest(session["inventory_id"], carton["carton_id"]).status_code, 503)

        self.groq.is_configured = True
        self.groq.suggest_faces.side_effect = GroqVisionUnavailable
        self.assertEqual(self.suggest(session["inventory_id"], carton["carton_id"]).status_code, 503)
        self.groq.suggest_faces.side_effect = GroqVisionRequestFailed
        provider_failure = self.suggest(session["inventory_id"], carton["carton_id"])
        self.assertEqual(provider_failure.status_code, 502)
        self.assertNotIn("GROQ_API_KEY", provider_failure.text)


if __name__ == "__main__":
    unittest.main()

"""API tests for the local planar carton-face measurement workflow."""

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


IMAGE_WIDTH = 500
IMAGE_HEIGHT = 400
FACE_CORNERS = [(200, 50), (300, 50), (300, 130), (200, 130)]


def encoded_image(width=IMAGE_WIDTH, height=IMAGE_HEIGHT):
    image = np.full((height, width, 3), 235, dtype=np.uint8)
    success, encoded = cv2.imencode(".jpg", image)
    if not success:
        raise AssertionError("Could not encode synthetic test image")
    return encoded.tobytes()


def reference_payload(corners=None):
    return {
        "reference_width_cm": 10,
        "reference_height_cm": 8,
        "corners_px": corners or [
            {"x": 50, "y": 50},
            {"x": 150, "y": 50},
            {"x": 150, "y": 130},
            {"x": 50, "y": 130},
        ],
        "coplanar_with_carton_face": True,
    }


def face_payload(points=FACE_CORNERS):
    return {"corners_px": [{"x": float(x), "y": float(y)} for x, y in points]}


class MeasureFaceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        cls.groq_factory_patch.stop()

    def setUp(self):
        self.client.app.state.inventory_service = InventoryService()

    def create_inventory(self, box=None):
        box = box or {"x1": 10, "y1": 10, "x2": 490, "y2": 390}
        response = self.client.post(
            "/api/v1/inventory/sessions",
            json={
                "source_detection": {
                    "model_name": "yolo26n",
                    "image_width": IMAGE_WIDTH,
                    "image_height": IMAGE_HEIGHT,
                    "total_carton_detections": 1,
                    "detections": [
                        {"class_name": "Carton", "confidence": 0.94, "bounding_box": box}
                    ],
                }
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        return body, body["cartons"][0]

    def measure(
        self, inventory_id, carton_id, *, image=None, calibration=None, face=None, user_confirmed=True
    ):
        return self.client.post(
            f"/api/v1/inventory/sessions/{inventory_id}/cartons/{carton_id}/dimensions/measure-face",
            files={
                "file": ("cargo.jpg", image if image is not None else encoded_image(), "image/jpeg"),
                "calibration": (
                    None,
                    json.dumps(calibration if calibration is not None else reference_payload()),
                ),
                "carton_face": (
                    None,
                    json.dumps(face if face is not None else face_payload()),
                ),
                "user_confirmed": (None, str(user_confirmed).lower()),
            },
        )

    def test_successful_front_facing_measurement_and_existing_dimensions_unchanged(self):
        session, carton = self.create_inventory()
        saved_dimensions = self.client.put(
            f"/api/v1/inventory/sessions/{session['inventory_id']}/cartons/{carton['carton_id']}/dimensions",
            json={"length": 31, "width": 23, "height": 17, "unit": "cm"},
        ).json()["dimensions"]

        response = self.measure(session["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "face_measured")
        self.assertEqual(body["face_measurement"]["dimension_1"], 10.0)
        self.assertEqual(body["face_measurement"]["dimension_2"], 8.0)
        self.assertEqual(body["face_measurement"]["source"], "opencv_planar_estimate")
        self.assertTrue(body["face_measurement"]["is_estimate"])
        self.assertTrue(body["unresolved_dimension"])
        self.assertEqual(body["calibration_evidence"]["reference_width_cm"], 10)
        self.assertIn("The third physical dimension", " ".join(body["limitations"]))

        persisted = self.client.get(f"/api/v1/inventory/sessions/{session['inventory_id']}").json()
        self.assertEqual(persisted["cartons"][0]["dimensions"], saved_dimensions)

    def test_successful_perspective_distorted_measurement(self):
        reference_pixels = np.asarray(
            [(80, 60), (260, 80), (240, 230), (60, 210)], dtype=np.float32
        )
        reference_world = np.asarray([(0, 0), (10, 0), (10, 8), (0, 8)], dtype=np.float32)
        world_to_image = cv2.getPerspectiveTransform(reference_world, reference_pixels)
        face_world = np.asarray([(12, 1), (22, 1), (22, 7), (12, 7)], dtype=np.float32).reshape(1, 4, 2)
        face_pixels = cv2.perspectiveTransform(face_world, world_to_image).reshape(4, 2)
        calibration = reference_payload(
            [{"x": float(x), "y": float(y)} for x, y in reference_pixels]
        )
        face = face_payload([tuple(point) for point in face_pixels])
        session, carton = self.create_inventory()

        response = self.measure(
            session["inventory_id"], carton["carton_id"], calibration=calibration, face=face
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["face_measurement"]
        self.assertAlmostEqual(result["dimension_1"], 10.0, delta=0.1)
        self.assertAlmostEqual(result["dimension_2"], 6.0, delta=0.1)

    def test_missing_inventory_and_carton(self):
        missing_inventory = "00000000-0000-0000-0000-000000000001"
        missing_carton = "00000000-0000-0000-0000-000000000002"
        self.assertEqual(self.measure(missing_inventory, missing_carton).status_code, 404)
        session, _ = self.create_inventory()
        self.assertEqual(self.measure(session["inventory_id"], missing_carton).status_code, 404)

    def test_confirmed_inventory_is_rejected(self):
        session, carton = self.create_inventory()
        base = f"/api/v1/inventory/sessions/{session['inventory_id']}"
        self.client.put(
            f"{base}/cartons/{carton['carton_id']}/dimensions",
            json={"length": 10, "width": 10, "height": 10, "unit": "cm"},
        )
        self.client.post(f"{base}/cartons/{carton['carton_id']}/dimensions/verify")
        self.client.post(f"{base}/cartons/{carton['carton_id']}/verify")
        self.assertEqual(self.client.post(f"{base}/confirm").status_code, 200)
        response = self.measure(session["inventory_id"], carton["carton_id"])
        self.assertEqual(response.status_code, 409)

    def test_manual_carton_without_yolo_box_is_rejected(self):
        session, _ = self.create_inventory()
        response = self.client.post(
            f"/api/v1/inventory/sessions/{session['inventory_id']}/cartons",
            json={"class_name": "Manual carton"},
        )
        carton = response.json()["cartons"][-1]
        result = self.measure(session["inventory_id"], carton["carton_id"])
        self.assertEqual(result.status_code, 409)

    def test_invalid_image_is_rejected_by_shared_decoder(self):
        session, carton = self.create_inventory()
        response = self.measure(session["inventory_id"], carton["carton_id"], image=b"not an image")
        self.assertEqual(response.status_code, 400)

    def test_measurement_requires_explicit_user_confirmation(self):
        session, carton = self.create_inventory()
        response = self.measure(
            session["inventory_id"], carton["carton_id"], user_confirmed=False
        )
        self.assertEqual(response.status_code, 409)

    def test_uploaded_image_dimensions_must_match_inventory(self):
        session, carton = self.create_inventory()
        response = self.measure(
            session["inventory_id"], carton["carton_id"], image=encoded_image(250, 200)
        )
        self.assertEqual(response.status_code, 409)

    def test_invalid_calibration_is_rejected(self):
        session, carton = self.create_inventory()
        calibration = reference_payload()
        calibration["coplanar_with_carton_face"] = False
        response = self.measure(session["inventory_id"], carton["carton_id"], calibration=calibration)
        self.assertEqual(response.status_code, 422)

    def test_invalid_face_corner_order_is_rejected(self):
        session, carton = self.create_inventory()
        reversed_points = [(200, 50), (200, 130), (300, 130), (300, 50)]
        response = self.measure(
            session["inventory_id"], carton["carton_id"], face=face_payload(reversed_points)
        )
        self.assertEqual(response.status_code, 422)

    def test_face_corners_outside_selected_carton_box_are_rejected(self):
        session, carton = self.create_inventory(
            box={"x1": 180, "y1": 30, "x2": 320, "y2": 150}
        )
        outside_face = [(400, 50), (450, 50), (450, 100), (400, 100)]
        response = self.measure(
            session["inventory_id"], carton["carton_id"], face=face_payload(outside_face)
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("2px tolerance", response.json()["detail"])

    def test_insufficient_information_response_has_no_measurements(self):
        session, carton = self.create_inventory()
        insufficient = PlanarMeasurementResult(
            status="insufficient_information",
            face_width_cm=None,
            face_height_cm=None,
            third_dimension_cm=None,
            third_dimension_status="unresolved",
            is_estimate=False,
            reason_code="invalid_geometry",
            uncertainty="Insufficient geometric information.",
        )
        with patch("inventory.router.estimate_planar_face_dimensions", return_value=insufficient):
            response = self.measure(session["inventory_id"], carton["carton_id"])

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "insufficient_information")
        self.assertIsNone(body["face_measurement"])
        self.assertTrue(body["unresolved_dimension"])
        self.assertEqual(body["reason_code"], "invalid_geometry")

    def test_existing_inventory_and_manual_dimension_routes_remain_available(self):
        session, carton = self.create_inventory()
        path = f"/api/v1/inventory/sessions/{session['inventory_id']}/cartons/{carton['carton_id']}/dimensions"
        self.assertEqual(
            self.client.put(path, json={"length": 30, "width": 20, "height": 10}).status_code,
            200,
        )
        self.assertEqual(self.client.get(f"/api/v1/inventory/sessions/{session['inventory_id']}").status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()

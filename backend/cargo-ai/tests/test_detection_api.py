"""API-level tests for YOLO26n detection and upload validation."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT
from app.main import app
from analysis.groq_service import GroqVisionRequestFailed
from detection.uploads import MAX_UPLOAD_BYTES, decode_uploaded_image


SAMPLE_IMAGE = PROJECT_ROOT / "frontend" / "assets" / "container-open-transparent.png"
MOCK_YOLO_RESULT = {
    "model_name": "yolo26n",
    "image_width": 1672,
    "image_height": 941,
    "total_carton_detections": 1,
    "detections": [
        {
            "class_name": "Carton",
            "confidence": 0.96,
            "bounding_box": {"x1": 20, "y1": 30, "x2": 150, "y2": 180},
        }
    ],
    "inference_time_ms": 12.4,
}
MOCK_GROQ_RESULT = {
    "provider": "groq",
    "model": "qwen/qwen3.8-27b",
    "analysis_type": "visual_observation_estimate",
    "carton_count_estimate": {"value": 2, "is_ai_estimate": True, "verified": False},
    "observations": {
        "visible_carton_descriptions": ["Brown cardboard cartons."],
        "shipping_labels": [],
        "handling_symbols": [],
        "packaging_condition": "No obvious damage is visible.",
        "uncertainties": ["Some cartons may be occluded."],
    },
}


class DetectionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.groq_service = SimpleNamespace(
            is_configured=True,
            analyze=AsyncMock(),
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
        self.groq_service.is_configured = True
        self.groq_service.analyze.reset_mock()
        self.groq_service.analyze.side_effect = None

    def test_health_endpoint_is_preserved(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_models_endpoint_is_preserved(self) -> None:
        response = self.client.get("/models")
        self.assertEqual(response.status_code, 200)
        model = next(item for item in response.json()["models"] if item["name"] == "yolo26n")
        self.assertTrue(model["checkpoints"]["best.pt"])

    def test_rejects_unsupported_media_type(self) -> None:
        response = self.client.post(
            "/api/v1/detection/yolo",
            files={"file": ("notes.txt", b"not an image", "text/plain")},
        )
        self.assertEqual(response.status_code, 415)

    def test_rejects_invalid_image_data(self) -> None:
        response = self.client.post(
            "/api/v1/detection/yolo",
            files={"file": ("broken.png", b"not a PNG", "image/png")},
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_oversized_upload(self) -> None:
        response = self.client.post(
            "/api/v1/detection/yolo",
            files={"file": ("large.png", b"x" * (MAX_UPLOAD_BYTES + 1), "image/png")},
        )
        self.assertEqual(response.status_code, 413)

    def test_runs_inference_on_sample_image(self) -> None:
        self.assertTrue(SAMPLE_IMAGE.is_file(), f"Missing sample image: {SAMPLE_IMAGE}")
        with SAMPLE_IMAGE.open("rb") as sample:
            response = self.client.post(
                "/api/v1/detection/yolo",
                files={"file": ("container.png", sample, "image/png")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["model_name"], "yolo26n")
        self.assertGreater(body["image_width"], 0)
        self.assertGreater(body["image_height"], 0)
        self.assertGreater(body["total_carton_detections"], 0)
        self.assertEqual(body["total_carton_detections"], len(body["detections"]))
        self.assertGreater(body["inference_time_ms"], 0)

        for detection in body["detections"]:
            self.assertEqual(detection["class_name"].lower(), "carton")
            self.assertGreaterEqual(detection["confidence"], 0)
            self.assertLessEqual(detection["confidence"], 1)
            bounds = detection["bounding_box"]
            self.assertGreaterEqual(bounds["x1"], 0)
            self.assertGreaterEqual(bounds["y1"], 0)
            self.assertLessEqual(bounds["x2"], body["image_width"])
            self.assertLessEqual(bounds["y2"], body["image_height"])

    def test_annotated_endpoint_returns_decodable_jpeg(self) -> None:
        original_bytes = SAMPLE_IMAGE.read_bytes()
        original_image = cv2.imdecode(np.frombuffer(original_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(original_image)
        success, original_jpeg = cv2.imencode(
            ".jpg", original_image, [cv2.IMWRITE_JPEG_QUALITY, 90]
        )
        self.assertTrue(success)

        response = self.client.post(
            "/api/v1/detection/yolo/annotated",
            files={"file": ("container.png", original_bytes, "image/png")},
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertNotEqual(response.content, original_jpeg.tobytes())
        decoded = cv2.imdecode(np.frombuffer(response.content, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded.shape[:2], original_image.shape[:2])

    def test_annotated_endpoint_rejects_invalid_uploads(self) -> None:
        unsupported = self.client.post(
            "/api/v1/detection/yolo/annotated",
            files={"file": ("notes.txt", b"not an image", "text/plain")},
        )
        invalid_image = self.client.post(
            "/api/v1/detection/yolo/annotated",
            files={"file": ("broken.png", b"not a PNG", "image/png")},
        )

        self.assertEqual(unsupported.status_code, 415)
        self.assertEqual(invalid_image.status_code, 400)

    def test_zero_detections_returns_unmodified_image_as_jpeg(self) -> None:
        service = self.client.app.state.yolo_detection_service
        source_image = np.full((80, 120, 3), (215, 225, 235), dtype=np.uint8)
        original_image = source_image.copy()
        empty_result = SimpleNamespace(names={0: "Carton"}, boxes=[])

        with patch.object(service.model, "predict", return_value=[empty_result]):
            jpeg_bytes = service.detect_annotated(source_image)

        np.testing.assert_array_equal(source_image, original_image)
        decoded = cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded.shape[:2], source_image.shape[:2])

    def test_groq_endpoint_returns_mocked_visual_observations(self) -> None:
        mocked_result = {
            "provider": "groq",
            "model": "qwen/qwen3.8-27b",
            "analysis_type": "visual_observation_estimate",
            "carton_count_estimate": {
                "value": 4,
                "is_ai_estimate": True,
                "verified": False,
            },
            "observations": {
                "visible_carton_descriptions": ["Brown cardboard cartons stacked in rows."],
                "shipping_labels": [
                    {"readable_text": "FRAGILE", "legibility": "readable", "notes": "Front carton"}
                ],
                "handling_symbols": [],
                "packaging_condition": "No obvious damage is visible.",
                "uncertainties": ["Some cartons are partially occluded."],
            },
        }
        self.groq_service.analyze.reset_mock()
        self.groq_service.analyze.return_value = mocked_result
        with SAMPLE_IMAGE.open("rb") as sample:
            response = self.client.post(
                "/api/v1/analysis/groq",
                files={"file": ("container.png", sample, "image/png")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), mocked_result)
        self.assertTrue(response.json()["carton_count_estimate"]["is_ai_estimate"])
        self.assertFalse(response.json()["carton_count_estimate"]["verified"])
        self.groq_service.analyze.assert_awaited_once()
        self.assertIsInstance(self.groq_service.analyze.await_args.args[0], np.ndarray)

    def test_groq_endpoint_handles_missing_key_and_provider_errors(self) -> None:
        self.groq_service.is_configured = False
        missing_key = self.client.post(
            "/api/v1/analysis/groq",
            files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
        )
        self.groq_service.is_configured = True

        self.groq_service.analyze.reset_mock()
        self.groq_service.analyze.side_effect = GroqVisionRequestFailed()
        provider_error = self.client.post(
            "/api/v1/analysis/groq",
            files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
        )
        self.groq_service.analyze.side_effect = None

        self.assertEqual(missing_key.status_code, 503)
        self.assertEqual(provider_error.status_code, 502)

    def test_groq_endpoint_reuses_upload_validation(self) -> None:
        unsupported = self.client.post(
            "/api/v1/analysis/groq",
            files={"file": ("notes.txt", b"not an image", "text/plain")},
        )
        oversized = self.client.post(
            "/api/v1/analysis/groq",
            files={"file": ("large.png", b"x" * (MAX_UPLOAD_BYTES + 1), "image/png")},
        )

        self.assertEqual(unsupported.status_code, 415)
        self.assertEqual(oversized.status_code, 413)

    def test_combined_endpoint_returns_both_service_results(self) -> None:
        yolo_service = self.client.app.state.yolo_detection_service
        self.groq_service.analyze.side_effect = None
        self.groq_service.analyze.return_value = MOCK_GROQ_RESULT
        with (
            patch.object(yolo_service, "detect", return_value=MOCK_YOLO_RESULT) as detect,
            patch(
                "analysis.router.decode_uploaded_image",
                new_callable=AsyncMock,
                wraps=decode_uploaded_image,
            ) as decode,
        ):
            response = self.client.post(
                "/api/v1/analysis/combined",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["workflow_status"], "success")
        self.assertEqual(body["yolo_detection"], {"status": "success", "result": MOCK_YOLO_RESULT})
        self.assertEqual(body["groq_analysis"], {"status": "success", "result": MOCK_GROQ_RESULT})
        self.assertTrue(body["groq_analysis"]["result"]["carton_count_estimate"]["is_ai_estimate"])
        self.assertFalse(body["groq_analysis"]["result"]["carton_count_estimate"]["verified"])
        detect.assert_called_once()
        decode.assert_awaited_once()
        self.groq_service.analyze.assert_awaited_once()
        self.assertEqual(detect.call_args.args[0].shape, self.groq_service.analyze.await_args.args[0].shape)

    def test_combined_endpoint_keeps_yolo_result_when_groq_fails(self) -> None:
        yolo_service = self.client.app.state.yolo_detection_service
        self.groq_service.analyze.side_effect = GroqVisionRequestFailed()
        with patch.object(yolo_service, "detect", return_value=MOCK_YOLO_RESULT):
            response = self.client.post(
                "/api/v1/analysis/combined",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["workflow_status"], "partial_success")
        self.assertEqual(body["yolo_detection"]["result"], MOCK_YOLO_RESULT)
        self.assertEqual(body["groq_analysis"]["status"], "failed")
        self.assertEqual(body["groq_analysis"]["error"]["code"], "groq_analysis_failed")
        self.assertNotIn("stack", body["groq_analysis"]["error"]["message"].lower())

    def test_combined_endpoint_keeps_groq_result_when_yolo_fails(self) -> None:
        yolo_service = self.client.app.state.yolo_detection_service
        self.groq_service.analyze.side_effect = None
        self.groq_service.analyze.return_value = MOCK_GROQ_RESULT
        with patch.object(yolo_service, "detect", side_effect=RuntimeError("internal YOLO details")):
            response = self.client.post(
                "/api/v1/analysis/combined",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["workflow_status"], "partial_success")
        self.assertEqual(body["yolo_detection"]["status"], "failed")
        self.assertEqual(body["yolo_detection"]["error"]["code"], "yolo_inference_failed")
        self.assertNotIn("internal YOLO details", response.text)
        self.assertEqual(body["groq_analysis"]["result"], MOCK_GROQ_RESULT)

    def test_combined_endpoint_reports_both_failures(self) -> None:
        yolo_service = self.client.app.state.yolo_detection_service
        self.groq_service.analyze.side_effect = GroqVisionRequestFailed()
        with patch.object(yolo_service, "detect", side_effect=RuntimeError("private details")):
            response = self.client.post(
                "/api/v1/analysis/combined",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )

        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertEqual(body["workflow_status"], "failed")
        self.assertEqual(body["yolo_detection"]["status"], "failed")
        self.assertEqual(body["groq_analysis"]["status"], "failed")
        self.assertNotIn("private details", response.text)

    def test_combined_endpoint_returns_503_when_both_services_unavailable(self) -> None:
        self.groq_service.is_configured = False
        with patch.object(self.client.app.state, "yolo_detection_service", None):
            response = self.client.post(
                "/api/v1/analysis/combined",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )
        self.groq_service.is_configured = True

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["workflow_status"], "failed")

    def test_combined_endpoint_preserves_invalid_upload_responses(self) -> None:
        invalid_image = self.client.post(
            "/api/v1/analysis/combined",
            files={"file": ("broken.png", b"not an image", "image/png")},
        )
        oversized = self.client.post(
            "/api/v1/analysis/combined",
            files={"file": ("large.png", b"x" * (MAX_UPLOAD_BYTES + 1), "image/png")},
        )
        unsupported = self.client.post(
            "/api/v1/analysis/combined",
            files={"file": ("notes.txt", b"not an image", "text/plain")},
        )

        self.assertEqual(invalid_image.status_code, 400)
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(unsupported.status_code, 415)

    def test_existing_yolo_unavailable_error_is_http_503(self) -> None:
        with patch.object(self.client.app.state, "yolo_detection_service", None):
            response = self.client.post(
                "/api/v1/detection/yolo",
                files={"file": ("container.png", SAMPLE_IMAGE.read_bytes(), "image/png")},
            )
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()

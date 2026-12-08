"""Local-development CORS policy tests for the FastAPI application."""

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import cors_allowed_origins
from app.main import app


class CorsConfigurationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_allowed_localhost_origin(self) -> None:
        response = self.client.get("/health", headers={"Origin": "http://localhost:5500"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:5500")

    def test_allowed_loopback_ip_origin(self) -> None:
        response = self.client.get("/health", headers={"Origin": "http://127.0.0.1:5500"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://127.0.0.1:5500")

    def test_disallowed_origin_is_not_exposed(self) -> None:
        response = self.client.get("/health", headers={"Origin": "http://localhost:3000"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.headers.get("access-control-allow-origin"))

    def test_json_preflight_allows_only_configured_methods_and_headers(self) -> None:
        response = self.client.options(
            "/api/v1/inventory/sessions",
            headers={
                "Origin": "http://localhost:5500",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:5500")
        self.assertEqual(response.headers.get("access-control-allow-credentials"), None)
        self.assertEqual(
            set(response.headers["access-control-allow-methods"].split(", ")),
            {"GET", "POST", "PUT", "PATCH", "DELETE"},
        )
        allowed_headers = {header.strip().lower() for header in response.headers["access-control-allow-headers"].split(",")}
        self.assertTrue({"authorization", "content-type"}.issubset(allowed_headers))

    def test_multipart_preflight_allows_upload_endpoint(self) -> None:
        response = self.client.options(
            "/api/v1/detection/yolo",
            headers={
                "Origin": "http://127.0.0.1:5500",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://127.0.0.1:5500")
        self.assertIn("content-type", response.headers["access-control-allow-headers"].lower())

    def test_disallowed_origin_preflight_is_rejected(self) -> None:
        response = self.client.options(
            "/api/v1/analysis/groq",
            headers={
                "Origin": "https://unapproved.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(response.headers.get("access-control-allow-origin"))

    def test_cors_origin_configuration_is_explicit_and_local_by_default(self) -> None:
        self.assertEqual(
            cors_allowed_origins(),
            ["http://localhost:5500", "http://127.0.0.1:5500"],
        )
        self.assertNotIn("*", cors_allowed_origins())

    def test_explicit_origin_override_and_wildcard_rejection(self) -> None:
        with patch.dict("os.environ", {"SMARTCARGO_CORS_ORIGINS": "https://app.example.com, https://admin.example.com"}):
            self.assertEqual(
                cors_allowed_origins(),
                ["https://app.example.com", "https://admin.example.com"],
            )
        with patch.dict("os.environ", {"SMARTCARGO_CORS_ORIGINS": "*"}):
            with self.assertRaises(ValueError):
                cors_allowed_origins()
        with patch.dict("os.environ", {"SMARTCARGO_CORS_ORIGINS": "https://*.example.com"}):
            with self.assertRaises(ValueError):
                cors_allowed_origins()

    def test_existing_service_and_api_routes_remain_registered(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.json(), {"status": "ok", "service": "smartcargo-ai"})
        self.assertEqual(self.client.get("/models").status_code, 200)

        paths = app.openapi()["paths"]
        for route in (
            "/api/v1/detection/yolo",
            "/api/v1/analysis/groq",
            "/api/v1/inventory/sessions",
        ):
            self.assertIn(route, paths)


if __name__ == "__main__":
    unittest.main()

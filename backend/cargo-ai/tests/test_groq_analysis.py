"""Groq Vision service tests using a fully mocked async SDK response."""

import asyncio
import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np

from analysis.groq_service import GROQ_MODEL, GroqVisionService


class GroqVisionServiceTests(unittest.TestCase):
    def test_sends_vision_request_and_formats_mocked_json(self) -> None:
        observations = {
            "visible_carton_descriptions": ["Brown cartons stacked inside a container."],
            "estimated_visible_carton_count": 3,
            "shipping_labels": [
                {"readable_text": "FRAGILE", "legibility": "readable", "notes": "On a front carton."}
            ],
            "handling_symbols": [
                {
                    "symbol": "this way up",
                    "visible_marking": "Two upward arrows",
                    "legibility": "clear",
                    "notes": "Printed on the lower carton.",
                }
            ],
            "packaging_condition": "Most visible boxes appear intact.",
            "uncertainties": ["Several cartons are partly hidden."],
        }
        completion = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(observations)))]
        )
        create_completion = AsyncMock(return_value=completion)
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create_completion)),
            close=AsyncMock(),
        )

        with patch("analysis.groq_service.AsyncGroq", return_value=client) as groq_client:
            service = GroqVisionService("test-key-is-not-used-for-network")
            source_image = np.full((48, 72, 3), 180, dtype=np.uint8)
            result = asyncio.run(service.analyze(source_image))

        groq_client.assert_called_once()
        self.assertEqual(groq_client.call_args.kwargs["api_key"], "test-key-is-not-used-for-network")
        request = create_completion.await_args.kwargs
        self.assertEqual(request["model"], GROQ_MODEL)
        self.assertTrue(request["response_format"]["json_schema"]["strict"])
        content = request["messages"][1]["content"]
        self.assertIn("Do not estimate physical dimensions or depth", content[0]["text"])
        self.assertIn("data:image/jpeg;base64,", content[1]["image_url"]["url"])
        image_data = base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1])
        decoded_image = cv2.imdecode(np.frombuffer(image_data, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded_image.shape[:2], source_image.shape[:2])
        self.assertEqual(result["model"], GROQ_MODEL)
        self.assertEqual(result["carton_count_estimate"]["value"], 3)
        self.assertTrue(result["carton_count_estimate"]["is_ai_estimate"])
        self.assertFalse(result["carton_count_estimate"]["verified"])
        self.assertEqual(result["observations"]["shipping_labels"], observations["shipping_labels"])


if __name__ == "__main__":
    unittest.main()

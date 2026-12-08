"""Groq face-suggestion service tests without network access."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np

from analysis.groq_service import (
    FACE_SUGGESTION_SCHEMA,
    GROQ_MODEL,
    GroqVisionRequestFailed,
    GroqVisionService,
)


def valid_payload():
    return {
        "face_candidates": [
            {
                "face_type": "front",
                "corners_normalized": [
                    {"x": 0.2, "y": 0.2},
                    {"x": 0.7, "y": 0.2},
                    {"x": 0.7, "y": 0.7},
                    {"x": 0.2, "y": 0.7},
                ],
                "confidence": "medium",
                "explanation": "Four corners appear visible.",
                "uncertainty_flags": [],
            }
        ],
        "reference_candidates": [
            {
                "marker_type": "printed label",
                "visible_text": "50 mm",
                "corners_normalized": None,
                "confidence": "low",
                "explanation": "Marker edges are partly hidden.",
                "uncertainty_flags": ["partial_occlusion"],
            }
        ],
        "limitations": ["Corners are approximate."],
    }


class GroqFaceSuggestionServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=AsyncMock(
                        return_value=SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(content=json.dumps(valid_payload()))
                                )
                            ]
                        )
                    )
                )
            ),
            close=AsyncMock(),
        )

    def service(self):
        with patch("analysis.groq_service.AsyncGroq", return_value=self.client):
            return GroqVisionService("test-key-not-used-for-network")

    def suggest(self, service):
        return asyncio.run(
            service.suggest_faces(
                np.zeros((80, 120, 3), dtype=np.uint8),
                np.zeros((40, 50, 3), dtype=np.uint8),
                image_width=120,
                image_height=80,
                carton_bounding_box={"x1": 10, "y1": 10, "x2": 110, "y2": 70},
                crop_bounds={"x1": 10, "y1": 10, "x2": 110, "y2": 70},
            )
        )

    def test_uses_existing_model_two_image_views_and_strict_coordinate_prompt(self):
        service = self.service()

        result = self.suggest(service)

        request = self.client.chat.completions.create.await_args.kwargs
        self.assertEqual(request["model"], GROQ_MODEL)
        self.assertEqual(request["response_format"]["json_schema"]["schema"], FACE_SUGGESTION_SCHEMA)
        self.assertTrue(request["response_format"]["json_schema"]["strict"])
        message = request["messages"][1]["content"]
        prompt = message[0]["text"]
        self.assertIn("normalized x and y in [0.0, 1.0]", prompt)
        self.assertIn("Do not infer marker dimensions", prompt)
        self.assertEqual(sum(block["type"] == "image_url" for block in message), 2)
        self.assertEqual(result["face_candidates"][0]["confidence"], "medium")
        self.assertIsNone(result["reference_candidates"][0]["corners_normalized"])

    def test_malformed_groq_json_is_rejected(self):
        self.client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="{not json"))]
        )
        with self.assertRaises(GroqVisionRequestFailed):
            self.suggest(self.service())

    def test_invalid_normalized_coordinates_and_extra_measurements_are_rejected(self):
        for mutate in (
            lambda payload: payload["face_candidates"][0]["corners_normalized"][0].update(x=1.2),
            lambda payload: payload["face_candidates"][0].update(length_cm=35),
            lambda payload: payload["face_candidates"][0].update(confidence=0.98),
        ):
            payload = valid_payload()
            mutate(payload)
            self.client.chat.completions.create.return_value = SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )
            with self.subTest(payload=payload), self.assertRaises(GroqVisionRequestFailed):
                self.suggest(self.service())


if __name__ == "__main__":
    unittest.main()

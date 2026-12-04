"""Asynchronous Groq Vision integration for cargo image observations."""

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from dotenv import load_dotenv
from groq import APITimeoutError, AsyncGroq, GroqError

logger = logging.getLogger(__name__)

GROQ_MODEL = "qwen/qwen3.8-27b"
GROQ_IMAGE_DATA_URI_LIMIT = 19 * 1024 * 1024
SERVICE_ROOT = Path(__file__).resolve().parents[1]

ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "visible_carton_descriptions": {
            "type": "array",
            "items": {"type": "string"},
        },
        "estimated_visible_carton_count": {
            "anyOf": [
                {"type": "integer", "minimum": 0},
                {"type": "null"},
            ]
        },
        "shipping_labels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "readable_text": {"type": "string"},
                    "legibility": {
                        "type": "string",
                        "enum": ["readable", "partial", "unreadable"],
                    },
                    "notes": {"type": "string"},
                },
                "required": ["readable_text", "legibility", "notes"],
                "additionalProperties": False,
            },
        },
        "handling_symbols": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "visible_marking": {"type": "string"},
                    "legibility": {
                        "type": "string",
                        "enum": ["clear", "partial", "uncertain"],
                    },
                    "notes": {"type": "string"},
                },
                "required": ["symbol", "visible_marking", "legibility", "notes"],
                "additionalProperties": False,
            },
        },
        "packaging_condition": {"type": "string"},
        "uncertainties": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "visible_carton_descriptions",
        "estimated_visible_carton_count",
        "shipping_labels",
        "handling_symbols",
        "packaging_condition",
        "uncertainties",
    ],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You are a careful visual observer for cargo handling. Analyze only what is visibly supported by the image. Do not infer hidden cartons. Estimate only the number of cartons visibly distinguishable; return null if a useful estimate is not possible. Treat label text as uncertain unless it is clearly legible. Mention handling symbols only when visibly present. Do not invent physical dimensions, measurements in centimetres, depth, volume, or other quantities that cannot be measured from a single RGB image. Clearly describe occlusion, blur, cropping, or other limitations. Return only the requested structured fields."""

USER_PROMPT = """Analyze this cargo image and report:
1. Brief descriptions of visible cartons and boxes.
2. An estimate of the number of cartons visibly distinguishable, or null if uncertain.
3. Visible shipping-label text, keeping partial or unreadable text marked as such.
4. Visible handling symbols, especially fragile, keep dry, and this way up.
5. Visible packaging condition, such as crushing, tears, moisture, or intact appearance.
6. Uncertainty and image limitations.

The count is an AI estimate, not a verified detection count. Do not estimate physical dimensions or depth."""


class GroqVisionError(Exception):
    """Base error for safe Groq Vision failures."""


class GroqVisionUnavailable(GroqVisionError):
    """Raised when the API key or client is unavailable."""


class GroqVisionTimeout(GroqVisionError):
    """Raised when Groq does not respond before the configured timeout."""


class GroqVisionRequestFailed(GroqVisionError):
    """Raised for provider or response parsing failures."""


class GroqVisionImageTooLarge(GroqVisionError):
    """Raised if JPEG/base64 conversion exceeds the provider payload limit."""


class GroqVisionService:
    """Use one async Groq client per FastAPI process, when configured."""

    def __init__(self, api_key: str | None) -> None:
        self._client = (
            AsyncGroq(api_key=api_key, timeout=60.0, max_retries=1)
            if api_key
            else None
        )

    @classmethod
    def from_environment(cls) -> "GroqVisionService":
        """Load local .env values without replacing explicitly exported variables."""
        load_dotenv(SERVICE_ROOT / ".env", override=False)
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        return cls(api_key or None)

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    async def analyze(self, image: np.ndarray) -> dict[str, object]:
        """Encode the image in memory, call Groq Vision, and normalize its JSON."""
        if self._client is None:
            raise GroqVisionUnavailable

        try:
            image_bytes = await asyncio.to_thread(self._encode_jpeg, image)
            base64_image = base64.b64encode(image_bytes).decode("ascii")
            image_data_uri = f"data:image/jpeg;base64,{base64_image}"
            if len(image_data_uri) > GROQ_IMAGE_DATA_URI_LIMIT:
                raise GroqVisionImageTooLarge

            completion = await self._client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": USER_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {"url": image_data_uri},
                            },
                        ],
                    },
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "cargo_image_observations",
                        "strict": True,
                        "schema": ANALYSIS_SCHEMA,
                    },
                },
                temperature=0.2,
                max_completion_tokens=1200,
            )
            content = completion.choices[0].message.content
            if not content:
                raise GroqVisionRequestFailed
            observations = json.loads(content)
            return self._format_response(observations)
        except APITimeoutError as error:
            raise GroqVisionTimeout from error
        except GroqVisionError:
            raise
        except (GroqError, json.JSONDecodeError, IndexError, AttributeError, TypeError, ValueError) as error:
            raise GroqVisionRequestFailed from error

    @staticmethod
    def _encode_jpeg(image: np.ndarray) -> bytes:
        encoded, image_buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not encoded:
            raise GroqVisionRequestFailed
        return image_buffer.tobytes()

    @staticmethod
    def _format_response(observations: Any) -> dict[str, object]:
        if not isinstance(observations, dict):
            raise GroqVisionRequestFailed

        estimate = observations.get("estimated_visible_carton_count")
        if isinstance(estimate, bool) or not isinstance(estimate, int) or estimate < 0:
            estimate = None

        return {
            "provider": "groq",
            "model": GROQ_MODEL,
            "analysis_type": "visual_observation_estimate",
            "carton_count_estimate": {
                "value": estimate,
                "is_ai_estimate": True,
                "verified": False,
            },
            "observations": {
                "visible_carton_descriptions": GroqVisionService._string_list(
                    observations.get("visible_carton_descriptions")
                ),
                "shipping_labels": GroqVisionService._object_list(
                    observations.get("shipping_labels")
                ),
                "handling_symbols": GroqVisionService._object_list(
                    observations.get("handling_symbols")
                ),
                "packaging_condition": GroqVisionService._string(
                    observations.get("packaging_condition")
                ),
                "uncertainties": GroqVisionService._string_list(
                    observations.get("uncertainties")
                ),
            },
        }

    @staticmethod
    def _string(value: object) -> str:
        return value.strip() if isinstance(value, str) else "Unable to assess from the image."

    @staticmethod
    def _string_list(value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    @staticmethod
    def _object_list(value: object) -> list[dict[str, str]]:
        if not isinstance(value, list):
            return []
        return [
            {str(key): str(item) for key, item in entry.items() if isinstance(item, (str, int, float, bool))}
            for entry in value
            if isinstance(entry, dict)
        ]

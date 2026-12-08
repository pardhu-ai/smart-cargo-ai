"""Project paths and model checkpoint configuration."""

import os
from pathlib import Path


# app/config.py -> cargo-ai -> backend -> project root
PROJECT_ROOT = Path(__file__).resolve().parents[3]
MODELS_ROOT = PROJECT_ROOT / "models"

MODEL_CHECKPOINTS = {
    "yolo8n": ("best.pt", "last.pt"),
    "yolo11n": ("best.pt", "last.pt"),
    "yolo26n": ("best.pt", "last.pt"),
}

DEFAULT_CORS_ALLOWED_ORIGINS = (
    "http://localhost:5500",
    "http://127.0.0.1:5500",
)


def cors_allowed_origins() -> list[str]:
    """Return explicit browser origins; production can provide a comma-separated override."""
    configured = os.getenv("SMARTCARGO_CORS_ORIGINS")
    if configured is None:
        return list(DEFAULT_CORS_ALLOWED_ORIGINS)

    origins = [origin.strip() for origin in configured.split(",") if origin.strip()]
    if not origins or any("*" in origin for origin in origins):
        raise ValueError("SMARTCARGO_CORS_ORIGINS must contain explicit origins, not a wildcard")
    return origins


def checkpoint_path(model_name: str, checkpoint_name: str) -> Path:
    """Return a checkpoint path after validating it stays under models/."""
    if model_name not in MODEL_CHECKPOINTS:
        raise ValueError(f"Unknown model: {model_name}")
    if checkpoint_name not in MODEL_CHECKPOINTS[model_name]:
        raise ValueError(f"Unknown checkpoint: {checkpoint_name}")

    candidate = (MODELS_ROOT / model_name / checkpoint_name).resolve()
    if not candidate.is_relative_to(MODELS_ROOT.resolve()):
        raise ValueError("Checkpoint path escapes the models directory")
    return candidate

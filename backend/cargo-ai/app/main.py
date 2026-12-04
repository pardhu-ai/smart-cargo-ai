"""SmartCargo AI FastAPI application."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from analysis.groq_service import GroqVisionService
from analysis.router import router as analysis_router
from app.config import MODEL_CHECKPOINTS, checkpoint_path
from detection.router import router as detection_router
from detection.service import YoloDetectionService


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Load the trained YOLO26n model once when the service starts."""
    application.state.yolo_detection_service = YoloDetectionService(
        checkpoint_path("yolo26n", "best.pt")
    )
    groq_vision_service = GroqVisionService.from_environment()
    application.state.groq_vision_service = groq_vision_service
    yield
    application.state.yolo_detection_service = None
    await groq_vision_service.close()
    application.state.groq_vision_service = None

app = FastAPI(
    title="SmartCargo AI Service",
    description="AI service for SmartCargo cargo detection and optimization.",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(detection_router)
app.include_router(analysis_router)


@app.get("/health", tags=["service"])
def health() -> dict[str, str]:
    """Report that the AI service process is responding."""
    return {"status": "ok", "service": "smartcargo-ai"}


@app.get("/models", tags=["models"])
def models() -> dict[str, list[dict[str, object]]]:
    """List configured model families and checkpoint file availability."""
    available_models = []
    for model_name, checkpoint_names in MODEL_CHECKPOINTS.items():
        checkpoints = {
            checkpoint_name: checkpoint_path(model_name, checkpoint_name).is_file()
            for checkpoint_name in checkpoint_names
        }
        available_models.append(
            {
                "name": model_name,
                "checkpoints": checkpoints,
                "available": any(checkpoints.values()),
            }
        )
    return {"models": available_models}

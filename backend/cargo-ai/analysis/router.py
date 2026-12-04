"""Groq Vision HTTP endpoint."""

import logging

import numpy as np
from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from analysis.groq_service import (
    GroqVisionImageTooLarge,
    GroqVisionRequestFailed,
    GroqVisionTimeout,
    GroqVisionUnavailable,
)
from detection.uploads import decode_uploaded_image

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


@router.post("/groq")
async def analyze_cargo_image(
    request: Request,
    file: UploadFile = File(...),
) -> dict[str, object]:
    """Return Groq's visual observations, separate from YOLO detection results."""
    image: np.ndarray = await decode_uploaded_image(file)
    service = getattr(request.app.state, "groq_vision_service", None)
    if service is None or not service.is_configured:
        raise HTTPException(
            status_code=503,
            detail="Groq Vision is not configured. Set GROQ_API_KEY in the environment or .env file.",
        )

    try:
        return await service.analyze(image)
    except GroqVisionUnavailable as error:
        raise HTTPException(status_code=503, detail="Groq Vision is not configured.") from error
    except GroqVisionImageTooLarge as error:
        raise HTTPException(status_code=413, detail="Image is too large to send to Groq Vision.") from error
    except GroqVisionTimeout as error:
        logger.warning("Groq Vision request timed out")
        raise HTTPException(status_code=504, detail="Groq Vision request timed out.") from error
    except GroqVisionRequestFailed as error:
        logger.warning("Groq Vision request failed")
        raise HTTPException(status_code=502, detail="Groq Vision could not analyze the image.") from error
    except Exception as error:
        # Do not log provider exceptions; they may contain request metadata.
        logger.warning("Groq Vision request failed")
        raise HTTPException(status_code=502, detail="Groq Vision could not analyze the image.") from error

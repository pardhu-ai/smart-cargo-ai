"""Groq Vision HTTP endpoint."""

import asyncio
import logging

import numpy as np
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from analysis.groq_service import (
    GroqVisionImageTooLarge,
    GroqVisionRequestFailed,
    GroqVisionTimeout,
    GroqVisionUnavailable,
)
from detection.uploads import decode_uploaded_image

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


class YoloServiceUnavailable(Exception):
    """Raised when the startup-loaded YOLO service is not available."""


async def _run_yolo(service: object, image: np.ndarray) -> dict[str, object]:
    if service is None:
        raise YoloServiceUnavailable
    return await run_in_threadpool(service.detect, image)


async def _run_groq(service: object, image: np.ndarray) -> dict[str, object]:
    if service is None or not service.is_configured:
        raise GroqVisionUnavailable
    return await service.analyze(image)


def _success_section(result: object) -> dict[str, object]:
    return {"status": "success", "result": result}


def _failure_section(error: Exception, service_name: str) -> dict[str, object]:
    if isinstance(error, YoloServiceUnavailable):
        code, message = "yolo_unavailable", "YOLO26n detection is unavailable."
    elif isinstance(error, GroqVisionUnavailable):
        code, message = "groq_unavailable", "Groq Vision is not configured or unavailable."
    elif isinstance(error, GroqVisionTimeout):
        code, message = "groq_timeout", "Groq Vision request timed out."
    elif isinstance(error, GroqVisionImageTooLarge):
        code, message = "groq_image_too_large", "The image is too large for Groq Vision."
    elif service_name == "yolo":
        code, message = "yolo_inference_failed", "YOLO26n could not analyze the image."
    else:
        code, message = "groq_analysis_failed", "Groq Vision could not analyze the image."

    # Only fixed, sanitized codes are logged; exception text and provider details are omitted.
    logger.warning("Combined analysis service failed (service=%s, code=%s)", service_name, code)
    return {"status": "failed", "error": {"code": code, "message": message}}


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


@router.post("/combined", response_model=None)
async def analyze_cargo_image_combined(
    request: Request,
    file: UploadFile = File(...),
) -> dict[str, object] | JSONResponse:
    """Run YOLO detection and Groq visual analysis on one validated image."""
    image = await decode_uploaded_image(file)
    yolo_service = getattr(request.app.state, "yolo_detection_service", None)
    groq_service = getattr(request.app.state, "groq_vision_service", None)

    yolo_result, groq_result = await asyncio.gather(
        _run_yolo(yolo_service, image),
        _run_groq(groq_service, image),
        return_exceptions=True,
    )

    if isinstance(yolo_result, BaseException) and not isinstance(yolo_result, Exception):
        raise yolo_result
    if isinstance(groq_result, BaseException) and not isinstance(groq_result, Exception):
        raise groq_result

    yolo_ok = not isinstance(yolo_result, Exception)
    groq_ok = not isinstance(groq_result, Exception)
    yolo_section = (
        _success_section(yolo_result)
        if yolo_ok
        else _failure_section(yolo_result, "yolo")
    )
    groq_section = (
        _success_section(groq_result)
        if groq_ok
        else _failure_section(groq_result, "groq")
    )
    response: dict[str, object] = {
        "workflow_status": (
            "success" if yolo_ok and groq_ok else "partial_success" if yolo_ok or groq_ok else "failed"
        ),
        "yolo_detection": yolo_section,
        "groq_analysis": groq_section,
    }

    if yolo_ok or groq_ok:
        return response

    error_codes = {
        yolo_section["error"]["code"],
        groq_section["error"]["code"],
    }
    status_code = (
        503
        if error_codes & {"yolo_unavailable", "groq_unavailable"}
        else 502
    )
    return JSONResponse(status_code=status_code, content=response)

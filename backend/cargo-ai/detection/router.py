"""HTTP routes for cargo image detection."""

import logging

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from detection.service import YoloDetectionService
from detection.uploads import decode_uploaded_image

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/detection", tags=["detection"])


async def _run_detection(
    request: Request,
    file: UploadFile,
    *,
    annotated: bool,
) -> dict[str, object] | Response:
    image = await decode_uploaded_image(file)
    detection_service = getattr(request.app.state, "yolo_detection_service", None)
    if detection_service is None:
        raise HTTPException(status_code=503, detail="The YOLO26n detection model is unavailable.")

    try:
        if annotated:
            jpeg_data = await run_in_threadpool(detection_service.detect_annotated, image)
            return Response(content=jpeg_data, media_type="image/jpeg")
        return await run_in_threadpool(detection_service.detect, image)
    except Exception as error:
        logger.exception("YOLO26n %s request failed", "annotation" if annotated else "inference")
        raise HTTPException(status_code=500, detail="YOLO26n detection failed.") from error


@router.post("/yolo")
async def detect_cartons(request: Request, file: UploadFile = File(...)) -> dict[str, object]:
    """Detect cartons in an uploaded image using the startup-loaded YOLO26n model."""
    result = await _run_detection(request, file, annotated=False)
    assert isinstance(result, dict)
    return result


@router.post("/yolo/annotated")
async def detect_cartons_annotated(request: Request, file: UploadFile = File(...)) -> Response:
    """Return the uploaded image annotated with YOLO26n carton detections."""
    result = await _run_detection(request, file, annotated=True)
    assert isinstance(result, Response)
    return result

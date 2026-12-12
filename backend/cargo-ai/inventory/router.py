"""HTTP endpoints for temporary cargo inventory and carton verification."""

import json
import logging
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status
from pydantic import ValidationError

from analysis.face_schemas import GroqFaceSuggestionPayload
from analysis.groq_service import (
    GroqVisionImageTooLarge,
    GroqVisionRequestFailed,
    GroqVisionTimeout,
    GroqVisionUnavailable,
)
from detection.uploads import decode_uploaded_image
from inventory.imaging import crop_carton_image
from inventory.schemas import (
    AddCartonRequest,
    CalibrationReference,
    CartonFaceCorners,
    CreateMultiImageInventoryRequest,
    CreateInventoryRequest,
    CartonRecord,
    FaceMeasurement,
    FaceMeasurementResponse,
    FaceCandidateSuggestion,
    FaceSuggestionResponse,
    ImageScopedFaceMeasurementResponse,
    ImageScopedFaceSuggestionResponse,
    InventorySession,
    ImageDeletionResponse,
    InventoryImageInput,
    ManualDimensionsRequest,
    PartialDimensionsRequest,
    ReferenceMarkerSuggestion,
    UpdateImageMetadataRequest,
    UpdateCartonRequest,
)
from inventory.measurement import estimate_planar_face_dimensions
from inventory.service import (
    CartonNotFound,
    CartonDimensionsMissing,
    InventoryAlreadyConfirmed,
    InventoryNotFound,
    InventoryNotReady,
    InventoryImageNotFound,
    ImageHasCartons,
    InventoryService,
)

router = APIRouter(prefix="/api/v1/inventory", tags=["inventory"])
logger = logging.getLogger(__name__)
CARTON_FACE_BOUNDING_BOX_TOLERANCE_PX = 2.0
FACE_MEASUREMENT_LIMITATIONS = [
    "The reference and carton face must be coplanar; the image cannot independently verify this assumption.",
    "Corner selection, perspective distortion, and lens distortion can affect the estimate.",
    "The third physical dimension requires another calibrated view.",
]
FACE_SUGGESTION_LIMITATIONS = [
    "Groq coordinates are unverified visual suggestions and may be inaccurate.",
    "The user must review or correct every face corner before requesting measurement.",
    "No physical dimensions, marker size, or physical scale are inferred.",
    "A marker's physical size and coplanarity must be supplied or confirmed by the user.",
]


def _service(request: Request) -> InventoryService:
    service = getattr(request.app.state, "inventory_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Inventory service is unavailable.")
    return service


def _raise_inventory_error(error: Exception) -> None:
    if isinstance(error, InventoryNotFound):
        raise HTTPException(status_code=404, detail="Inventory session not found.") from error
    if isinstance(error, CartonNotFound):
        raise HTTPException(status_code=404, detail="Carton not found.") from error
    if isinstance(error, InventoryImageNotFound):
        raise HTTPException(status_code=404, detail="Inventory image not found.") from error
    if isinstance(error, ImageHasCartons):
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Image has associated cartons; explicitly request delete_cartons=true to cascade.",
                "carton_ids": [str(carton_id) for carton_id in error.carton_ids],
            },
        ) from error
    if isinstance(error, CartonDimensionsMissing):
        raise HTTPException(
            status_code=409,
            detail="Complete carton dimensions must exist before partial editing or verification.",
        ) from error
    if isinstance(error, InventoryAlreadyConfirmed):
        raise HTTPException(
            status_code=409,
            detail="This operation is not available while inventory is confirmed.",
        ) from error
    if isinstance(error, InventoryNotReady):
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Every carton must have verified carton review, complete dimensions, "
                    "and verified dimensions before inventory confirmation."
                ),
                "carton_failures": error.carton_failures,
            },
        ) from error
    if isinstance(error, ValueError):
        raise HTTPException(status_code=422, detail=str(error)) from error
    raise error


def _carton_image_context(
    service: InventoryService,
    inventory_id: UUID,
    carton_id: UUID,
    requested_image_id: UUID | None,
):
    """Resolve a carton against its true source image (or legacy session aliases)."""
    try:
        session = service.get(inventory_id)
    except InventoryNotFound as error:
        _raise_inventory_error(error)

    if session.status != "draft":
        raise HTTPException(status_code=409, detail="Confirmed inventory cannot be modified.")

    if requested_image_id is not None:
        try:
            image = service.get_image(inventory_id, requested_image_id)
        except InventoryImageNotFound as error:
            _raise_inventory_error(error)
        carton = next((item for item in session.cartons if item.carton_id == carton_id), None)
        if carton is None:
            raise HTTPException(status_code=404, detail="Carton not found.")
        if carton.source_image_id != requested_image_id:
            raise HTTPException(
                status_code=409,
                detail="Carton is not associated with the requested source image.",
            )
        image_width, image_height = image.image_width, image.image_height
    else:
        carton = next((item for item in session.cartons if item.carton_id == carton_id), None)
        if carton is None:
            raise HTTPException(status_code=404, detail="Carton not found.")
        if carton.source_image_id is not None:
            try:
                image = service.get_image(inventory_id, carton.source_image_id)
            except InventoryImageNotFound as error:
                _raise_inventory_error(error)
            image_width, image_height = image.image_width, image.image_height
        else:
            # Compatibility for session/carton records created before image IDs.
            image_width, image_height = session.image_width, session.image_height

    if carton.source != "yolo" or carton.bounding_box is None:
        raise HTTPException(
            status_code=409,
            detail="Face operations require a YOLO carton with a bounding box.",
        )
    box = carton.bounding_box
    if box.x1 < 0 or box.y1 < 0 or box.x2 > image_width or box.y2 > image_height:
        raise HTTPException(
            status_code=422,
            detail="The carton bounding box does not fit its associated source image.",
        )
    return session, carton, image_width, image_height


def _candidate_points(
    normalized_points: object,
    *,
    image_width: int,
    image_height: int,
    bounding_box: object | None = None,
) -> tuple[tuple | None, str | None]:
    """Convert a model quadrilateral to checked original-image pixel points."""
    if normalized_points is None:
        return None, None
    try:
        pixel_points = [
            {
                "x": float(point.x if hasattr(point, "x") else point["x"]) * (image_width - 1),
                "y": float(point.y if hasattr(point, "y") else point["y"]) * (image_height - 1),
            }
            for point in normalized_points
        ]
        checked = CartonFaceCorners.model_validate({"corners_px": pixel_points})
        checked.validate_image_bounds(image_width, image_height)
        coordinates = tuple(checked.corners_px)
        x_values = [point.x for point in coordinates]
        y_values = [point.y for point in coordinates]
        area = abs(
            sum(
                x_values[index] * y_values[(index + 1) % 4]
                - x_values[(index + 1) % 4] * y_values[index]
                for index in range(4)
            )
            / 2
        )
        if area < 1.0:
            return None, "invalid_corner_geometry"
        if bounding_box is not None:
            tolerance = CARTON_FACE_BOUNDING_BOX_TOLERANCE_PX
            if any(
                point.x < bounding_box.x1 - tolerance
                or point.x > bounding_box.x2 + tolerance
                or point.y < bounding_box.y1 - tolerance
                or point.y > bounding_box.y2 + tolerance
                for point in coordinates
            ):
                return None, "outside_carton_box"
        return coordinates, None
    except (KeyError, TypeError, ValueError, ValidationError, OverflowError):
        return None, "invalid_corner_geometry"


async def _suggest_carton_faces_impl(
    inventory_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    *,
    image_id: UUID | None,
) -> FaceSuggestionResponse | ImageScopedFaceSuggestionResponse:
    """Suggest visible face and possible reference-marker corners without measuring."""
    service = _service(request)
    _, carton, expected_width, expected_height = _carton_image_context(
        service, inventory_id, carton_id, image_id
    )

    image = await decode_uploaded_image(file)
    image_height, image_width = image.shape[:2]
    if image_width != expected_width or image_height != expected_height:
        raise HTTPException(
            status_code=409,
            detail="Uploaded image dimensions do not match the selected source image.",
        )
    try:
        carton_crop, crop_bounds = crop_carton_image(
            image,
            carton.bounding_box,
            expected_image_width=expected_width,
            expected_image_height=expected_height,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail="The selected carton crop is invalid.") from error

    groq_service = getattr(request.app.state, "groq_vision_service", None)
    if groq_service is None or not getattr(groq_service, "is_configured", False):
        raise HTTPException(status_code=503, detail="Groq Vision is not configured.")

    try:
        raw_suggestions = await groq_service.suggest_faces(
            image,
            carton_crop,
            image_width=image_width,
            image_height=image_height,
            carton_bounding_box=carton.bounding_box.model_dump(),
            crop_bounds={
                "x1": crop_bounds.x1,
                "y1": crop_bounds.y1,
                "x2": crop_bounds.x2,
                "y2": crop_bounds.y2,
            },
        )
        suggestions = GroqFaceSuggestionPayload.model_validate_json(
            json.dumps(raw_suggestions), strict=True
        )
    except GroqVisionUnavailable as error:
        raise HTTPException(status_code=503, detail="Groq Vision is not configured.") from error
    except GroqVisionImageTooLarge as error:
        raise HTTPException(status_code=413, detail="Image is too large to send to Groq Vision.") from error
    except GroqVisionTimeout as error:
        logger.warning("Groq face suggestion request timed out")
        raise HTTPException(status_code=504, detail="Groq Vision request timed out.") from error
    except (GroqVisionRequestFailed, ValidationError) as error:
        logger.warning("Groq face suggestion response was invalid")
        raise HTTPException(status_code=502, detail="Groq Vision could not provide valid face suggestions.") from error
    except Exception as error:
        # Provider exception text can contain request metadata; never return or log it.
        logger.warning("Groq face suggestion request failed")
        raise HTTPException(status_code=502, detail="Groq Vision could not analyze this image.") from error

    face_candidates: list[FaceCandidateSuggestion] = []
    reference_candidates: list[ReferenceMarkerSuggestion] = []
    invalid_candidates_omitted_geometry = False
    for index, candidate in enumerate(suggestions.face_candidates, start=1):
        points, rejection_flag = _candidate_points(
            candidate.corners_normalized,
            image_width=image_width,
            image_height=image_height,
            bounding_box=carton.bounding_box,
        )
        uncertainty_flags = list(candidate.uncertainty_flags)
        if rejection_flag:
            uncertainty_flags.append(rejection_flag)
            invalid_candidates_omitted_geometry = True
        face_candidates.append(
            FaceCandidateSuggestion(
                candidate_id=f"face-{index}",
                face_type=candidate.face_type,
                corners_px=points,
                confidence=candidate.confidence,
                explanation=candidate.explanation,
                uncertainty_flags=uncertainty_flags,
                verified=False,
            )
        )

    for index, candidate in enumerate(suggestions.reference_candidates, start=1):
        points, rejection_flag = _candidate_points(
            candidate.corners_normalized,
            image_width=image_width,
            image_height=image_height,
        )
        uncertainty_flags = list(candidate.uncertainty_flags)
        if rejection_flag:
            uncertainty_flags.append(rejection_flag)
            invalid_candidates_omitted_geometry = True
        reference_candidates.append(
            ReferenceMarkerSuggestion(
                candidate_id=f"reference-{index}",
                marker_type=candidate.marker_type,
                visible_text=candidate.visible_text,
                corners_px=points,
                confidence=candidate.confidence,
                explanation=candidate.explanation,
                uncertainty_flags=uncertainty_flags,
                verified=False,
            )
        )

    limitations = list(suggestions.limitations)
    limitations.extend(FACE_SUGGESTION_LIMITATIONS)
    if invalid_candidates_omitted_geometry:
        limitations.append(
            "One or more candidate corner sets failed server-side geometry or carton-box validation and were withheld."
        )
    response_fields = dict(
        status="suggestions_ready",
        carton_id=carton_id,
        image_width=image_width,
        image_height=image_height,
        user_confirmation_required=True,
        face_candidates=face_candidates,
        reference_candidates=reference_candidates,
        limitations=limitations,
    )
    if image_id is not None:
        return ImageScopedFaceSuggestionResponse(**response_fields, image_id=image_id)
    return FaceSuggestionResponse(**response_fields)


@router.post(
    "/sessions/{inventory_id}/cartons/{carton_id}/faces/suggest",
    response_model=FaceSuggestionResponse,
)
async def suggest_carton_faces(
    inventory_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
) -> FaceSuggestionResponse:
    """Legacy route; source image is resolved from the selected carton."""
    return await _suggest_carton_faces_impl(
        inventory_id, carton_id, request, file, image_id=None
    )


@router.post(
    "/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/faces/suggest",
    response_model=ImageScopedFaceSuggestionResponse,
)
async def suggest_carton_faces_for_image(
    inventory_id: UUID,
    image_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
) -> ImageScopedFaceSuggestionResponse:
    """Suggest visible faces using the specified carton source image."""
    return await _suggest_carton_faces_impl(
        inventory_id, carton_id, request, file, image_id=image_id
    )


@router.post("/sessions", response_model=InventorySession, status_code=status.HTTP_201_CREATED)
def create_inventory(
    body: CreateInventoryRequest,
    request: Request,
) -> InventorySession:
    """Create one pending carton record per YOLO detection in a successful result."""
    return _service(request).create(body)


@router.post("/sessions/batch", response_model=InventorySession, status_code=status.HTTP_201_CREATED)
def create_inventory_batch(
    body: CreateMultiImageInventoryRequest,
    request: Request,
) -> InventorySession:
    """Create one inventory session from multiple independent YOLO results."""
    try:
        return _service(request).create_multi(body)
    except ValueError as error:
        _raise_inventory_error(error)


@router.get("/sessions/{inventory_id}", response_model=InventorySession)
def get_inventory(inventory_id: UUID, request: Request) -> InventorySession:
    try:
        return _service(request).get(inventory_id)
    except (InventoryNotFound, CartonNotFound, InventoryImageNotFound) as error:
        _raise_inventory_error(error)


@router.post(
    "/sessions/{inventory_id}/images",
    response_model=InventorySession,
    status_code=status.HTTP_201_CREATED,
)
def add_inventory_image(
    inventory_id: UUID,
    body: InventoryImageInput,
    request: Request,
) -> InventorySession:
    try:
        return _service(request).add_image(inventory_id, body)
    except (InventoryNotFound, InventoryAlreadyConfirmed, ValueError) as error:
        _raise_inventory_error(error)


@router.patch("/sessions/{inventory_id}/images/{image_id}", response_model=InventorySession)
def update_inventory_image(
    inventory_id: UUID,
    image_id: UUID,
    body: UpdateImageMetadataRequest,
    request: Request,
) -> InventorySession:
    try:
        return _service(request).update_image_metadata(inventory_id, image_id, body)
    except (InventoryNotFound, InventoryImageNotFound, InventoryAlreadyConfirmed) as error:
        _raise_inventory_error(error)


@router.delete(
    "/sessions/{inventory_id}/images/{image_id}",
    response_model=ImageDeletionResponse,
)
def remove_inventory_image(
    inventory_id: UUID,
    image_id: UUID,
    request: Request,
    delete_cartons: bool = False,
) -> ImageDeletionResponse:
    """Delete an image; associated cartons require explicit cascade consent."""
    try:
        return _service(request).remove_image(
            inventory_id,
            image_id,
            delete_cartons=delete_cartons,
        )
    except (
        InventoryNotFound,
        InventoryImageNotFound,
        InventoryAlreadyConfirmed,
        ImageHasCartons,
    ) as error:
        _raise_inventory_error(error)


@router.post(
    "/sessions/{inventory_id}/images/{image_id}/cartons",
    response_model=InventorySession,
    status_code=status.HTTP_201_CREATED,
)
def add_carton_to_image(
    inventory_id: UUID,
    image_id: UUID,
    body: AddCartonRequest,
    request: Request,
) -> InventorySession:
    try:
        return _service(request).add_carton_to_image(inventory_id, image_id, body)
    except (
        InventoryNotFound,
        InventoryImageNotFound,
        InventoryAlreadyConfirmed,
        ValueError,
    ) as error:
        _raise_inventory_error(error)


@router.post(
    "/sessions/{inventory_id}/cartons",
    response_model=InventorySession,
    status_code=status.HTTP_201_CREATED,
)
def add_carton(
    inventory_id: UUID,
    body: AddCartonRequest,
    request: Request,
) -> InventorySession:
    try:
        return _service(request).add_carton(inventory_id, body)
    except (InventoryNotFound, InventoryAlreadyConfirmed, ValueError) as error:
        _raise_inventory_error(error)


@router.patch("/sessions/{inventory_id}/cartons/{carton_id}", response_model=InventorySession)
def update_carton(
    inventory_id: UUID,
    carton_id: UUID,
    body: UpdateCartonRequest,
    request: Request,
) -> InventorySession:
    try:
        return _service(request).update_carton(inventory_id, carton_id, body)
    except (InventoryNotFound, CartonNotFound, InventoryAlreadyConfirmed, ValueError) as error:
        _raise_inventory_error(error)


@router.put(
    "/sessions/{inventory_id}/cartons/{carton_id}/dimensions",
    response_model=CartonRecord,
)
def set_manual_dimensions(
    inventory_id: UUID,
    carton_id: UUID,
    body: ManualDimensionsRequest,
    request: Request,
) -> CartonRecord:
    """Save or replace manually entered dimensions for one carton."""
    try:
        return _service(request).set_manual_dimensions(inventory_id, carton_id, body)
    except (InventoryNotFound, CartonNotFound, InventoryAlreadyConfirmed) as error:
        _raise_inventory_error(error)


@router.patch(
    "/sessions/{inventory_id}/cartons/{carton_id}/dimensions",
    response_model=CartonRecord,
)
def update_dimensions(
    inventory_id: UUID,
    carton_id: UUID,
    body: PartialDimensionsRequest,
    request: Request,
) -> CartonRecord:
    """Update one or more manually measured axes of a complete dimension set."""
    try:
        return _service(request).update_dimensions(inventory_id, carton_id, body)
    except (
        InventoryNotFound,
        CartonNotFound,
        CartonDimensionsMissing,
        InventoryAlreadyConfirmed,
    ) as error:
        _raise_inventory_error(error)


@router.post(
    "/sessions/{inventory_id}/cartons/{carton_id}/dimensions/verify",
    response_model=CartonRecord,
)
def verify_dimensions(
    inventory_id: UUID,
    carton_id: UUID,
    request: Request,
) -> CartonRecord:
    """Confirm that the current manual or AI-suggested dimensions were reviewed."""
    try:
        return _service(request).verify_dimensions(inventory_id, carton_id)
    except (
        InventoryNotFound,
        CartonNotFound,
        CartonDimensionsMissing,
        InventoryAlreadyConfirmed,
    ) as error:
        _raise_inventory_error(error)


async def _measure_carton_face_impl(
    inventory_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    calibration: str = Form(...),
    carton_face: str = Form(...),
    user_confirmed: bool = Form(...),
    *,
    image_id: UUID | None,
) -> FaceMeasurementResponse | ImageScopedFaceMeasurementResponse:
    """Estimate the two dimensions of one declared coplanar carton face."""
    if not user_confirmed:
        raise HTTPException(
            status_code=409,
            detail="Review and explicitly confirm the carton face corners before measurement.",
        )
    service = _service(request)
    _, carton, expected_width, expected_height = _carton_image_context(
        service, inventory_id, carton_id, image_id
    )

    image = await decode_uploaded_image(file)
    image_height, image_width = image.shape[:2]
    if image_width != expected_width or image_height != expected_height:
        raise HTTPException(
            status_code=409,
            detail="Uploaded image dimensions do not match the selected source image.",
        )

    try:
        calibration_payload = json.loads(calibration)
        face_payload = json.loads(carton_face)
        calibration_reference = CalibrationReference.model_validate(calibration_payload)
        face_corners = CartonFaceCorners.model_validate(face_payload)
        calibration_reference.validate_image_bounds(image_width, image_height)
        face_corners.validate_image_bounds(image_width, image_height)
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
        raise HTTPException(
            status_code=422,
            detail="Calibration or carton face coordinates are invalid for this image.",
        ) from error

    box = carton.bounding_box
    tolerance = CARTON_FACE_BOUNDING_BOX_TOLERANCE_PX
    if any(
        point.x < box.x1 - tolerance
        or point.x > box.x2 + tolerance
        or point.y < box.y1 - tolerance
        or point.y > box.y2 + tolerance
        for point in face_corners.corners_px
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Carton face corners must fall within the selected carton's bounding box "
                f"(with {tolerance:g}px tolerance)."
            ),
        )

    try:
        carton_crop, crop_coordinates = crop_carton_image(
            image,
            box,
            expected_image_width=expected_width,
            expected_image_height=expected_height,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail="The selected carton crop is invalid.") from error
    if carton_crop.size == 0:
        raise HTTPException(status_code=422, detail="The selected carton crop is empty.")

    # Keep all geometry in the original-image frame: the reference may be outside
    # the carton crop, while crop creation validates/extracts the selected carton.
    result = estimate_planar_face_dimensions(
        image,
        calibration_reference,
        face_corners.corners_px,
        coplanar_with_reference=calibration_reference.coplanar_with_carton_face,
    )
    evidence = {
        "reference_width_cm": calibration_reference.reference_width_cm,
        "reference_height_cm": calibration_reference.reference_height_cm,
        "reference_corners_px": calibration_reference.corners_px,
        "carton_face_corners_px": face_corners.corners_px,
        "coplanarity_declared": True,
        "carton_crop_bounds_px": {
            "x1": crop_coordinates.x1,
            "y1": crop_coordinates.y1,
            "x2": crop_coordinates.x2,
            "y2": crop_coordinates.y2,
        },
    }

    if result.status != "estimated":
        response_fields = dict(
            status="insufficient_information",
            carton_id=carton_id,
            face_measurement=None,
            calibration_evidence=evidence,
            limitations=FACE_MEASUREMENT_LIMITATIONS,
            reason_code=result.reason_code,
        )
        if image_id is not None:
            return ImageScopedFaceMeasurementResponse(**response_fields, image_id=image_id)
        return FaceMeasurementResponse(**response_fields)

    response_fields = dict(
        status="face_measured",
        carton_id=carton_id,
        face_measurement=FaceMeasurement(
            dimension_1=result.face_width_cm,
            dimension_2=result.face_height_cm,
            unit="cm",
            source="opencv_planar_estimate",
            is_estimate=True,
        ),
        calibration_evidence=evidence,
        limitations=FACE_MEASUREMENT_LIMITATIONS,
    )
    if image_id is not None:
        return ImageScopedFaceMeasurementResponse(**response_fields, image_id=image_id)
    return FaceMeasurementResponse(**response_fields)


@router.post(
    "/sessions/{inventory_id}/cartons/{carton_id}/dimensions/measure-face",
    response_model=FaceMeasurementResponse,
)
async def measure_carton_face(
    inventory_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    calibration: str = Form(...),
    carton_face: str = Form(...),
    user_confirmed: bool = Form(...),
) -> FaceMeasurementResponse:
    """Legacy route; source image is resolved from the selected carton."""
    return await _measure_carton_face_impl(
        inventory_id,
        carton_id,
        request,
        file,
        calibration,
        carton_face,
        user_confirmed,
        image_id=None,
    )


@router.post(
    "/sessions/{inventory_id}/images/{image_id}/cartons/{carton_id}/dimensions/measure-face",
    response_model=ImageScopedFaceMeasurementResponse,
)
async def measure_carton_face_for_image(
    inventory_id: UUID,
    image_id: UUID,
    carton_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    calibration: str = Form(...),
    carton_face: str = Form(...),
    user_confirmed: bool = Form(...),
) -> ImageScopedFaceMeasurementResponse:
    """Measure a selected face in the specified carton source image."""
    return await _measure_carton_face_impl(
        inventory_id,
        carton_id,
        request,
        file,
        calibration,
        carton_face,
        user_confirmed,
        image_id=image_id,
    )


@router.delete("/sessions/{inventory_id}/cartons/{carton_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_carton(inventory_id: UUID, carton_id: UUID, request: Request) -> Response:
    try:
        _service(request).remove_carton(inventory_id, carton_id)
    except (InventoryNotFound, CartonNotFound, InventoryAlreadyConfirmed) as error:
        _raise_inventory_error(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sessions/{inventory_id}/cartons/{carton_id}/verify", response_model=InventorySession)
def verify_carton(inventory_id: UUID, carton_id: UUID, request: Request) -> InventorySession:
    try:
        return _service(request).verify_carton(inventory_id, carton_id)
    except (InventoryNotFound, CartonNotFound, InventoryAlreadyConfirmed) as error:
        _raise_inventory_error(error)


@router.post("/sessions/{inventory_id}/confirm", response_model=InventorySession)
def confirm_inventory(inventory_id: UUID, request: Request) -> InventorySession:
    try:
        return _service(request).confirm(inventory_id)
    except (InventoryNotFound, InventoryAlreadyConfirmed, InventoryNotReady) as error:
        _raise_inventory_error(error)

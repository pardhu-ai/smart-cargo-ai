"""Thread-safe, process-local cargo inventory operations."""

from functools import wraps
from threading import RLock
from typing import Callable, TypeVar
from uuid import UUID, uuid4

from inventory.schemas import (
    AddCartonRequest,
    CartonRecord,
    CreateMultiImageInventoryRequest,
    CreateInventoryRequest,
    InventoryImageInput,
    InventoryImageRecord,
    ImageDeletionResponse,
    InventorySession,
    MAX_CARTONS_PER_INVENTORY,
    MAX_IMAGES_PER_INVENTORY,
    ManualDimensionsRequest,
    PartialDimensionsRequest,
    OriginalDetection,
    PhysicalDimensions,
    SourceDetectionResult,
    UpdateImageMetadataRequest,
    UpdateCartonRequest,
)


class InventoryNotFound(Exception):
    """The requested inventory session does not exist."""


class CartonNotFound(Exception):
    """The requested carton does not exist in the inventory session."""


class InventoryImageNotFound(Exception):
    """The requested source image does not exist in the inventory session."""


class ImageHasCartons(Exception):
    """An image with associated cartons cannot be removed without explicit cascade."""

    def __init__(self, carton_ids: list[UUID]) -> None:
        super().__init__(carton_ids)
        self.carton_ids = carton_ids


class InventoryAlreadyConfirmed(Exception):
    """The requested operation is not allowed for the current inventory state."""


class InventoryNotReady(Exception):
    """One or more cartons do not meet final confirmation requirements."""

    def __init__(self, carton_failures: list[dict[str, object]]) -> None:
        super().__init__(carton_failures)
        self.carton_failures = carton_failures


class CartonDimensionsMissing(Exception):
    """The carton has no physical dimensions to verify."""


_Result = TypeVar("_Result")


def _packing_mutation(method: Callable[..., _Result]) -> Callable[..., _Result]:
    """Atomically reopen, mutate and version a session or restore it on error."""
    @wraps(method)
    def wrapped(self: "InventoryService", inventory_id: UUID, *args: object, **kwargs: object) -> _Result:
        with self._lock:
            session = self._get_session(inventory_id)
            before = session.model_copy(deep=True)
            session.status = "draft"
            session.confirmed_revision = None
            try:
                result = method(self, inventory_id, *args, **kwargs)
            except BaseException:
                self._sessions[inventory_id] = before
                raise

            session.revision += 1
            if isinstance(result, InventorySession):
                result.revision = session.revision
                result.confirmed_revision = None
            elif isinstance(result, ImageDeletionResponse):
                result.inventory.revision = session.revision
                result.inventory.confirmed_revision = None
            return result

    return wrapped


class InventoryService:
    """Manage temporary inventory sessions in this application process."""

    def __init__(self) -> None:
        self._sessions: dict[UUID, InventorySession] = {}
        self._lock = RLock()

    def assert_current_confirmation(self, inventory_id: UUID, revision: int) -> None:
        """Reject a packing result if confirmation changed during calculation."""
        with self._lock:
            session = self._get_session(inventory_id)
            if (
                session.status != "confirmed"
                or session.revision != revision
                or session.confirmed_revision != revision
            ):
                raise InventoryAlreadyConfirmed("Inventory changed while packing was calculated")

    def create(self, request: CreateInventoryRequest) -> InventorySession:
        # The original single-image request has no filename field. Keep that
        # contract intact and record a neutral placeholder instead of guessing.
        return self.create_multi(
            CreateMultiImageInventoryRequest(
                images=[InventoryImageInput(
                    original_filename="unknown",
                    source_detection=request.source_detection,
                )]
            )
        )

    def create_multi(self, request: CreateMultiImageInventoryRequest) -> InventorySession:
        """Create one session from independently validated image detections."""
        total_cartons = sum(len(item.source_detection.detections) for item in request.images)
        if total_cartons > MAX_CARTONS_PER_INVENTORY:
            raise ValueError(
                f"Inventory cannot contain more than {MAX_CARTONS_PER_INVENTORY} cartons"
            )

        images: list[InventoryImageRecord] = []
        cartons: list[CartonRecord] = []
        for image_input in request.images:
            source = image_input.source_detection
            image_id = uuid4()
            images.append(self._make_image_record(image_id, image_input))
            cartons.extend(self._make_yolo_cartons(source, image_id))

        primary = images[0]
        session = InventorySession(
            inventory_id=uuid4(),
            status="draft",
            model_name=primary.model_name,
            image_width=primary.image_width,
            image_height=primary.image_height,
            carton_count=len(cartons),
            cartons=cartons,
            images=images,
            primary_image_id=primary.image_id,
        )
        with self._lock:
            self._sessions[session.inventory_id] = session
        return session.model_copy(deep=True)

    @_packing_mutation
    def add_image(self, inventory_id: UUID, image_input: InventoryImageInput) -> InventorySession:
        """Attach a newly processed source image to an existing draft session."""
        with self._lock:
            session = self._get_draft(inventory_id)
            if len(session.images) >= MAX_IMAGES_PER_INVENTORY:
                raise ValueError(
                    f"Inventory cannot contain more than {MAX_IMAGES_PER_INVENTORY} images"
                )
            source = image_input.source_detection
            if len(session.cartons) + len(source.detections) > MAX_CARTONS_PER_INVENTORY:
                raise ValueError(
                    f"Inventory cannot contain more than {MAX_CARTONS_PER_INVENTORY} cartons"
                )
            image = self._make_image_record(uuid4(), image_input)
            cartons = self._make_yolo_cartons(source, image.image_id)
            session.images.append(image)
            if session.primary_image_id is None:
                session.primary_image_id = image.image_id
                session.model_name = image.model_name
                session.image_width = image.image_width
                session.image_height = image.image_height
            session.cartons.extend(cartons)
            session.carton_count = len(session.cartons)
            self._refresh_image_counts(session)
            return self._copy(session)

    def update_image_metadata(
        self,
        inventory_id: UUID,
        image_id: UUID,
        request: UpdateImageMetadataRequest,
    ) -> InventorySession:
        """Update the display filename without changing source-image geometry."""
        with self._lock:
            session = self._get_draft(inventory_id)
            image = self._get_image(session, image_id)
            replacement = image.model_copy(update={"original_filename": request.original_filename})
            session.images = [replacement if item.image_id == image_id else item for item in session.images]
            return self._copy(session)

    @_packing_mutation
    def remove_image(
        self,
        inventory_id: UUID,
        image_id: UUID,
        *,
        delete_cartons: bool = False,
    ) -> ImageDeletionResponse:
        """Remove an image, requiring explicit cascade when it owns cartons."""
        with self._lock:
            session = self._get_draft(inventory_id)
            image = self._get_image(session, image_id)
            associated = [carton for carton in session.cartons if carton.source_image_id == image_id]
            associated_ids = [carton.carton_id for carton in associated]
            if associated_ids and not delete_cartons:
                raise ImageHasCartons(associated_ids)

            if delete_cartons:
                session.cartons = [carton for carton in session.cartons if carton.source_image_id != image_id]
                session.carton_count = len(session.cartons)
            session.images = [item for item in session.images if item.image_id != image_id]

            if session.primary_image_id == image_id:
                if session.images:
                    primary = session.images[0]
                    session.primary_image_id = primary.image_id
                    session.model_name = primary.model_name
                    session.image_width = primary.image_width
                    session.image_height = primary.image_height
                else:
                    # No image remains. Keep the legacy image fields as the last
                    # primary snapshot; new image-scoped operations use image IDs.
                    session.primary_image_id = None

            self._refresh_image_counts(session)
            return ImageDeletionResponse(
                deleted_image_id=image.image_id,
                deleted_carton_ids=associated_ids if delete_cartons else [],
                inventory=self._copy(session),
            )

    def add_carton_to_image(
        self,
        inventory_id: UUID,
        image_id: UUID,
        request: AddCartonRequest,
    ) -> InventorySession:
        """Add a manual carton to the specified image using shared add logic."""
        with self._lock:
            session = self._get_session(inventory_id)
            self._get_image(session, image_id)
            image_request = AddCartonRequest.model_validate({
                **request.model_dump(exclude={"source_image_id"}),
                "source_image_id": image_id,
            })
            return self.add_carton(inventory_id, image_request)

    def get_image(self, inventory_id: UUID, image_id: UUID) -> InventoryImageRecord:
        """Return immutable metadata for an image within the specified session."""
        with self._lock:
            session = self._get_session(inventory_id)
            return self._copy_image(self._get_image(session, image_id))

    def set_primary_image(self, inventory_id: UUID, image_id: UUID) -> InventorySession:
        """Select the image whose metadata is mirrored by legacy session fields."""
        with self._lock:
            session = self._get_draft(inventory_id)
            image = self._get_image(session, image_id)
            session.primary_image_id = image.image_id
            session.model_name = image.model_name
            session.image_width = image.image_width
            session.image_height = image.image_height
            return self._copy(session)

    def get(self, inventory_id: UUID) -> InventorySession:
        with self._lock:
            return self._copy(self._get_session(inventory_id))

    @_packing_mutation
    def add_carton(self, inventory_id: UUID, request: AddCartonRequest) -> InventorySession:
        with self._lock:
            session = self._get_draft(inventory_id)
            if len(session.cartons) >= MAX_CARTONS_PER_INVENTORY:
                raise ValueError(
                    f"Inventory cannot contain more than {MAX_CARTONS_PER_INVENTORY} cartons"
                )
            source_image_id = request.source_image_id or session.primary_image_id
            if session.images:
                source_image = self._get_image(session, source_image_id)
                self._validate_box(request.bounding_box, source_image.image_width, source_image.image_height)
            else:
                source_image = None
                self._validate_box(request.bounding_box, session.image_width, session.image_height)

            carton = CartonRecord(
                carton_id=uuid4(),
                source="manual",
                class_name=request.class_name,
                confidence=None,
                bounding_box=request.bounding_box,
                original_detection=None,
                review_status="pending",
                source_image_id=source_image.image_id if source_image is not None else None,
            )
            session.cartons.append(carton)
            session.carton_count = len(session.cartons)
            self._refresh_image_counts(session)
            return self._copy(session)

    @_packing_mutation
    def update_carton(
        self,
        inventory_id: UUID,
        carton_id: UUID,
        request: UpdateCartonRequest,
    ) -> InventorySession:
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)

            if "class_name" in request.model_fields_set and request.class_name is not None:
                carton.class_name = request.class_name
            if "bounding_box" in request.model_fields_set:
                if carton.source == "yolo" and request.bounding_box is None:
                    raise ValueError("A YOLO carton must retain a bounding box")
                source_image = (
                    self._get_image(session, carton.source_image_id)
                    if carton.source_image_id is not None
                    else None
                )
                self._validate_box(
                    request.bounding_box,
                    source_image.image_width if source_image else session.image_width,
                    source_image.image_height if source_image else session.image_height,
                )
                carton.bounding_box = request.bounding_box
            carton.review_status = "pending"
            return self._copy(session)

    @_packing_mutation
    def set_manual_dimensions(
        self,
        inventory_id: UUID,
        carton_id: UUID,
        request: ManualDimensionsRequest,
    ) -> CartonRecord:
        """Replace a carton’s dimensions with user-entered, unverified centimetres."""
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            carton.dimensions = PhysicalDimensions(
                length=request.length,
                width=request.width,
                height=request.height,
                unit=request.unit,
                source="manual",
                is_estimate=False,
                verification_status="pending",
                axis_provenance=request.axis_provenance,
            )
            return carton.model_copy(deep=True)

    @_packing_mutation
    def update_dimensions(
        self,
        inventory_id: UUID,
        carton_id: UUID,
        request: PartialDimensionsRequest,
    ) -> CartonRecord:
        """Update selected axes manually and preserve provenance for untouched axes."""
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            if carton.dimensions is None:
                raise CartonDimensionsMissing

            updated = carton.dimensions.model_dump()
            provenance = updated["axis_provenance"]
            for axis in request.model_fields_set:
                updated[axis] = getattr(request, axis)
                provenance[axis] = {"source": "manual", "is_estimate": False}
            updated["verification_status"] = "pending"
            carton.dimensions = PhysicalDimensions.model_validate(updated)
            return carton.model_copy(deep=True)

    @_packing_mutation
    def verify_dimensions(self, inventory_id: UUID, carton_id: UUID) -> CartonRecord:
        """Mark existing carton dimensions verified without changing their provenance."""
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            if carton.dimensions is None:
                raise CartonDimensionsMissing
            carton.dimensions.verification_status = "verified"
            return carton.model_copy(deep=True)

    @_packing_mutation
    def remove_carton(self, inventory_id: UUID, carton_id: UUID) -> None:
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            source_image_id = carton.source_image_id
            session.cartons.remove(carton)
            # A carton deletion changes the reviewed contents of this source
            # image. Invalidate only the remaining cartons from that image so
            # the user must explicitly repeat both review checks for it.
            for remaining in session.cartons:
                if remaining.source_image_id == source_image_id:
                    remaining.review_status = "pending"
                    if remaining.dimensions is not None:
                        remaining.dimensions.verification_status = "pending"
            session.carton_count = len(session.cartons)
            self._refresh_image_counts(session)

    @_packing_mutation
    def verify_carton(self, inventory_id: UUID, carton_id: UUID) -> InventorySession:
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            carton.review_status = "verified"
            return self._copy(session)

    def confirm(self, inventory_id: UUID) -> InventorySession:
        with self._lock:
            session = self._get_draft(inventory_id)
            carton_failures: list[dict[str, object]] = []
            for carton in session.cartons:
                reasons: list[str] = []
                if carton.review_status != "verified":
                    reasons.append("carton_review_pending")

                dimensions = carton.dimensions
                if dimensions is None:
                    reasons.append("dimensions_missing")
                else:
                    missing_axes = [
                        axis
                        for axis in ("length", "width", "height")
                        if getattr(dimensions, axis, None) is None
                    ]
                    if missing_axes:
                        reasons.append("dimensions_incomplete")
                    if dimensions.verification_status != "verified":
                        reasons.append("dimension_verification_pending")

                if reasons:
                    failure: dict[str, object] = {
                        "carton_id": str(carton.carton_id),
                        "reasons": reasons,
                    }
                    if dimensions is not None and missing_axes:
                        failure["missing_axes"] = missing_axes
                    carton_failures.append(failure)

            if carton_failures:
                raise InventoryNotReady(carton_failures)
            session.status = "confirmed"
            session.confirmed_revision = session.revision
            return self._copy(session)

    def _get_session(self, inventory_id: UUID) -> InventorySession:
        session = self._sessions.get(inventory_id)
        if session is None:
            raise InventoryNotFound
        return session

    def _get_draft(self, inventory_id: UUID) -> InventorySession:
        session = self._get_session(inventory_id)
        if session.status != "draft":
            raise InventoryAlreadyConfirmed
        return session

    @staticmethod
    def _get_carton(session: InventorySession, carton_id: UUID) -> CartonRecord:
        for carton in session.cartons:
            if carton.carton_id == carton_id:
                return carton
        raise CartonNotFound

    @staticmethod
    def _get_image(session: InventorySession, image_id: UUID | None) -> InventoryImageRecord:
        if image_id is not None:
            for image in session.images:
                if image.image_id == image_id:
                    return image
        raise InventoryImageNotFound

    @staticmethod
    def _make_image_record(image_id: UUID, image_input: InventoryImageInput) -> InventoryImageRecord:
        source = image_input.source_detection
        return InventoryImageRecord(
            image_id=image_id,
            original_filename=image_input.original_filename,
            image_width=source.image_width,
            image_height=source.image_height,
            model_name=source.model_name,
            inference_time_ms=source.inference_time_ms,
            carton_count=len(source.detections),
        )

    @staticmethod
    def _make_yolo_cartons(source: SourceDetectionResult, image_id: UUID) -> list[CartonRecord]:
        return [
            CartonRecord(
                carton_id=uuid4(),
                source="yolo",
                class_name=detection.class_name,
                confidence=detection.confidence,
                bounding_box=detection.bounding_box,
                original_detection=OriginalDetection(
                    class_name=detection.class_name,
                    confidence=detection.confidence,
                    bounding_box=detection.bounding_box,
                ),
                review_status="pending",
                source_image_id=image_id,
            )
            for detection in source.detections
        ]

    @staticmethod
    def _refresh_image_counts(session: InventorySession) -> None:
        counts = {image.image_id: 0 for image in session.images}
        for carton in session.cartons:
            if carton.source_image_id in counts:
                counts[carton.source_image_id] += 1
        session.images = [
            image.model_copy(update={"carton_count": counts[image.image_id]})
            for image in session.images
        ]

    @staticmethod
    def _copy_image(image: InventoryImageRecord) -> InventoryImageRecord:
        return image.model_copy(deep=True)

    @staticmethod
    def _validate_box(box: object, image_width: int, image_height: int) -> None:
        if box is None:
            return
        if box.x2 > image_width or box.y2 > image_height:
            raise ValueError("Bounding box must fit within the source image")

    @staticmethod
    def _copy(session: InventorySession) -> InventorySession:
        return session.model_copy(deep=True)

"""Thread-safe, process-local cargo inventory operations."""

from threading import RLock
from uuid import UUID, uuid4

from inventory.schemas import (
    AddCartonRequest,
    CartonRecord,
    CreateInventoryRequest,
    InventorySession,
    MAX_CARTONS_PER_INVENTORY,
    ManualDimensionsRequest,
    PartialDimensionsRequest,
    OriginalDetection,
    PhysicalDimensions,
    UpdateCartonRequest,
)


class InventoryNotFound(Exception):
    """The requested inventory session does not exist."""


class CartonNotFound(Exception):
    """The requested carton does not exist in the inventory session."""


class InventoryAlreadyConfirmed(Exception):
    """The inventory is immutable after confirmation."""


class InventoryNotReady(Exception):
    """One or more cartons do not meet final confirmation requirements."""

    def __init__(self, carton_failures: list[dict[str, object]]) -> None:
        super().__init__(carton_failures)
        self.carton_failures = carton_failures


class CartonDimensionsMissing(Exception):
    """The carton has no physical dimensions to verify."""


class InventoryService:
    """Manage temporary inventory sessions in this application process."""

    def __init__(self) -> None:
        self._sessions: dict[UUID, InventorySession] = {}
        self._lock = RLock()

    def create(self, request: CreateInventoryRequest) -> InventorySession:
        source = request.source_detection
        cartons = [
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
            )
            for detection in source.detections
        ]
        session = InventorySession(
            inventory_id=uuid4(),
            status="draft",
            model_name=source.model_name,
            image_width=source.image_width,
            image_height=source.image_height,
            carton_count=len(cartons),
            cartons=cartons,
        )
        with self._lock:
            self._sessions[session.inventory_id] = session
        return session.model_copy(deep=True)

    def get(self, inventory_id: UUID) -> InventorySession:
        with self._lock:
            return self._copy(self._get_session(inventory_id))

    def add_carton(self, inventory_id: UUID, request: AddCartonRequest) -> InventorySession:
        with self._lock:
            session = self._get_draft(inventory_id)
            if len(session.cartons) >= MAX_CARTONS_PER_INVENTORY:
                raise ValueError(
                    f"Inventory cannot contain more than {MAX_CARTONS_PER_INVENTORY} cartons"
                )
            self._validate_box(request.bounding_box, session.image_width, session.image_height)

            carton = CartonRecord(
                carton_id=uuid4(),
                source="manual",
                class_name=request.class_name,
                confidence=None,
                bounding_box=request.bounding_box,
                original_detection=None,
                review_status="pending",
            )
            session.cartons.append(carton)
            session.carton_count = len(session.cartons)
            return self._copy(session)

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
                self._validate_box(request.bounding_box, session.image_width, session.image_height)
                carton.bounding_box = request.bounding_box
            carton.review_status = "pending"
            return self._copy(session)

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

    def verify_dimensions(self, inventory_id: UUID, carton_id: UUID) -> CartonRecord:
        """Mark existing carton dimensions verified without changing their provenance."""
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            if carton.dimensions is None:
                raise CartonDimensionsMissing
            carton.dimensions.verification_status = "verified"
            return carton.model_copy(deep=True)

    def remove_carton(self, inventory_id: UUID, carton_id: UUID) -> None:
        with self._lock:
            session = self._get_draft(inventory_id)
            carton = self._get_carton(session, carton_id)
            session.cartons.remove(carton)
            session.carton_count = len(session.cartons)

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
    def _validate_box(box: object, image_width: int, image_height: int) -> None:
        if box is None:
            return
        if box.x2 > image_width or box.y2 > image_height:
            raise ValueError("Bounding box must fit within the source image")

    @staticmethod
    def _copy(session: InventorySession) -> InventorySession:
        return session.model_copy(deep=True)

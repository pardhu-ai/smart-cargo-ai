"""Pydantic request and response models for cargo inventory sessions."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, computed_field, model_validator

from detection.uploads import MAX_IMAGE_PIXELS

MAX_CARTONS_PER_INVENTORY = 500
MAX_IMAGES_PER_INVENTORY = 50
MAX_DIMENSION_CM = 1000.0
ClassName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Confidence = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]
DimensionValueCm = Annotated[FiniteFloat, Field(gt=0.0, le=MAX_DIMENSION_CM)]


class InventorySchema(BaseModel):
    """Reject unexpected fields so estimates or client-supplied IDs are not consumed."""

    model_config = ConfigDict(extra="forbid")


class BoundingBox(InventorySchema):
    """Axis-aligned box in source-image pixel coordinates."""

    x1: FiniteFloat = Field(ge=0)
    y1: FiniteFloat = Field(ge=0)
    x2: FiniteFloat = Field(gt=0)
    y2: FiniteFloat = Field(gt=0)

    @model_validator(mode="after")
    def validate_order(self) -> "BoundingBox":
        if self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError("Bounding box must have positive width and height")
        return self


class ImagePoint(InventorySchema):
    """Point in the original uploaded image's pixel coordinate system."""

    x: FiniteFloat = Field(ge=0)
    y: FiniteFloat = Field(ge=0)


class CalibrationReference(InventorySchema):
    """Known-size rectangular reference on the same plane as the carton face."""

    reference_width_cm: DimensionValueCm
    reference_height_cm: DimensionValueCm
    corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint]
    coplanar_with_carton_face: Literal[True]

    @model_validator(mode="after")
    def validate_corner_order_and_area(self) -> "CalibrationReference":
        points = [(point.x, point.y) for point in self.corners_px]
        crosses = []
        for index in range(4):
            first = points[index]
            second = points[(index + 1) % 4]
            third = points[(index + 2) % 4]
            crosses.append(
                (second[0] - first[0]) * (third[1] - second[1])
                - (second[1] - first[1]) * (third[0] - second[0])
            )

        # The required order is clockwise in image coordinates (y increases downward).
        if any(cross <= 0 for cross in crosses):
            raise ValueError("Reference corners must be distinct, convex, and ordered clockwise")

        signed_area_twice = sum(
            points[index][0] * points[(index + 1) % 4][1]
            - points[(index + 1) % 4][0] * points[index][1]
            for index in range(4)
        )
        if signed_area_twice <= 0:
            raise ValueError("Reference rectangle must have positive area")
        return self

    def validate_image_bounds(self, image_width: int, image_height: int) -> None:
        """Reject points outside the decoded image; coordinates stay image-relative."""
        if image_width <= 0 or image_height <= 0:
            raise ValueError("Image dimensions must be positive")
        if any(
            point.x > image_width - 1 or point.y > image_height - 1
            for point in self.corners_px
        ):
            raise ValueError("Calibration reference corners must lie within the uploaded image")


class CartonFaceCorners(InventorySchema):
    """Four clockwise corners of the selected planar carton face."""

    corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint]

    @model_validator(mode="after")
    def validate_corner_order(self) -> "CartonFaceCorners":
        points = [(point.x, point.y) for point in self.corners_px]
        crosses = []
        for index in range(4):
            first = points[index]
            second = points[(index + 1) % 4]
            third = points[(index + 2) % 4]
            crosses.append(
                (second[0] - first[0]) * (third[1] - second[1])
                - (second[1] - first[1]) * (third[0] - second[0])
            )
        if any(cross <= 0 for cross in crosses):
            raise ValueError("Carton face corners must be distinct, convex, and ordered clockwise")
        return self

    def validate_image_bounds(self, image_width: int, image_height: int) -> None:
        if image_width <= 0 or image_height <= 0:
            raise ValueError("Image dimensions must be positive")
        if any(
            point.x > image_width - 1 or point.y > image_height - 1
            for point in self.corners_px
        ):
            raise ValueError("Carton face corners must lie within the uploaded image")


class CropBounds(InventorySchema):
    """Integer crop bounds in original-image coordinates; x2/y2 are exclusive."""

    x1: int = Field(ge=0)
    y1: int = Field(ge=0)
    x2: int = Field(gt=0)
    y2: int = Field(gt=0)


class FaceMeasurement(InventorySchema):
    dimension_1: DimensionValueCm
    dimension_2: DimensionValueCm
    unit: Literal["cm"] = "cm"
    source: Literal["opencv_planar_estimate"] = "opencv_planar_estimate"
    is_estimate: Literal[True] = True


class CalibrationEvidence(InventorySchema):
    reference_width_cm: DimensionValueCm
    reference_height_cm: DimensionValueCm
    reference_corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint]
    carton_face_corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint]
    coplanarity_declared: Literal[True] = True
    carton_crop_bounds_px: CropBounds


class FaceMeasurementResponse(InventorySchema):
    status: Literal["face_measured", "insufficient_information"]
    carton_id: UUID
    face_measurement: FaceMeasurement | None
    unresolved_dimension: Literal[True] = True
    calibration_evidence: CalibrationEvidence
    limitations: list[str]
    reason_code: str | None = None


class ImageScopedFaceMeasurementResponse(FaceMeasurementResponse):
    """Face measurement response tied to the exact inventory image."""

    image_id: UUID


class FaceCandidateSuggestion(InventorySchema):
    candidate_id: str
    face_type: Literal["front", "side", "top", "unknown"]
    corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint] | None
    confidence: Literal["low", "medium", "high"]
    explanation: str
    uncertainty_flags: list[str]
    verified: Literal[False] = False


class ReferenceMarkerSuggestion(InventorySchema):
    candidate_id: str
    marker_type: str
    visible_text: str | None
    corners_px: tuple[ImagePoint, ImagePoint, ImagePoint, ImagePoint] | None
    confidence: Literal["low", "medium", "high"]
    explanation: str
    uncertainty_flags: list[str]
    verified: Literal[False] = False


class FaceSuggestionResponse(InventorySchema):
    status: Literal["suggestions_ready"]
    carton_id: UUID
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    user_confirmation_required: Literal[True] = True
    face_candidates: list[FaceCandidateSuggestion]
    reference_candidates: list[ReferenceMarkerSuggestion]
    limitations: list[str]


class ImageScopedFaceSuggestionResponse(FaceSuggestionResponse):
    """Face suggestions tied to the exact inventory image."""

    image_id: UUID


class SourceDetection(InventorySchema):
    class_name: ClassName
    confidence: Confidence
    bounding_box: BoundingBox


class SourceDetectionResult(InventorySchema):
    model_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    total_carton_detections: int = Field(ge=0, le=MAX_CARTONS_PER_INVENTORY)
    detections: list[SourceDetection] = Field(max_length=MAX_CARTONS_PER_INVENTORY)
    inference_time_ms: FiniteFloat | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_detection_result(self) -> "SourceDetectionResult":
        if self.image_width * self.image_height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions exceed the 40 megapixel limit")
        if self.total_carton_detections != len(self.detections):
            raise ValueError("total_carton_detections must match detections length")

        for detection in self.detections:
            box = detection.bounding_box
            if box.x2 > self.image_width or box.y2 > self.image_height:
                raise ValueError("Bounding box must fit within the source image")
        return self


class InventoryImageInput(InventorySchema):
    """One independently processed source image and its YOLO result."""

    original_filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    source_detection: SourceDetectionResult


class CreateMultiImageInventoryRequest(InventorySchema):
    """Input for creating one session from one or more independent images."""

    images: list[InventoryImageInput] = Field(min_length=1, max_length=MAX_IMAGES_PER_INVENTORY)


class UpdateImageMetadataRequest(InventorySchema):
    """Editable display metadata only; image geometry/model data are immutable."""

    original_filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None = None

    @model_validator(mode="after")
    def require_metadata_update(self) -> "UpdateImageMetadataRequest":
        if not self.model_fields_set:
            raise ValueError("At least one image metadata field is required")
        if self.original_filename is None:
            raise ValueError("original_filename cannot be null")
        return self


class OriginalDetection(InventorySchema):
    """Immutable snapshot of the YOLO values that seeded a carton record."""

    class_name: ClassName
    confidence: Confidence
    bounding_box: BoundingBox


class PhysicalDimensions(InventorySchema):
    """Carton dimensions in centimetres, with their measurement provenance."""

    length: DimensionValueCm
    width: DimensionValueCm
    height: DimensionValueCm
    unit: Literal["cm"] = "cm"
    source: Literal["manual", "ai", "mixed"]
    is_estimate: bool
    verification_status: Literal["pending", "verified"] = "pending"
    axis_provenance: "AxisProvenanceSet | None" = None

    @model_validator(mode="after")
    def validate_measurement_source(self) -> "PhysicalDimensions":
        if self.axis_provenance is None:
            if self.source == "mixed":
                raise ValueError("Mixed dimensions require provenance for every axis")
            if self.source == "manual" and self.is_estimate:
                raise ValueError("Manual dimensions cannot be marked as estimates")
            if self.source == "ai" and not self.is_estimate:
                raise ValueError("AI dimensions must be marked as estimates")
            legacy_source = "manual" if self.source == "manual" else "ai"
            self.axis_provenance = AxisProvenanceSet(
                length=AxisProvenance(source=legacy_source, is_estimate=self.is_estimate),
                width=AxisProvenance(source=legacy_source, is_estimate=self.is_estimate),
                height=AxisProvenance(source=legacy_source, is_estimate=self.is_estimate),
            )

        axis_sources = {
            self.axis_provenance.length.source,
            self.axis_provenance.width.source,
            self.axis_provenance.height.source,
        }
        has_estimate = any(
            provenance.is_estimate
            for provenance in (
                self.axis_provenance.length,
                self.axis_provenance.width,
                self.axis_provenance.height,
            )
        )
        self.source = "manual" if axis_sources == {"manual"} else (
            "ai" if "manual" not in axis_sources else "mixed"
        )
        self.is_estimate = has_estimate
        return self


class AxisProvenance(InventorySchema):
    """Origin of one physical dimension axis."""

    source: Literal["manual", "opencv_planar_estimate", "ai"]
    is_estimate: bool

    @model_validator(mode="after")
    def validate_source_estimate_pair(self) -> "AxisProvenance":
        if self.source == "manual" and self.is_estimate:
            raise ValueError("Manual axis values cannot be marked as estimates")
        if self.source in {"opencv_planar_estimate", "ai"} and not self.is_estimate:
            raise ValueError("Estimated axis values must be marked as estimates")
        return self


class AxisProvenanceSet(InventorySchema):
    """Provenance for every stored axis; legacy `ai` is retained when derived."""

    length: AxisProvenance
    width: AxisProvenance
    height: AxisProvenance


class ManualDimensionsRequest(InventorySchema):
    """Complete dimensions, optionally carrying provenance for estimated axes."""

    length: DimensionValueCm
    width: DimensionValueCm
    height: DimensionValueCm
    unit: Literal["cm"] = "cm"
    axis_provenance: AxisProvenanceSet | None = None

    @model_validator(mode="after")
    def validate_request_axis_sources(self) -> "ManualDimensionsRequest":
        if self.axis_provenance is not None and any(
            getattr(self.axis_provenance, axis).source == "ai"
            for axis in ("length", "width", "height")
        ):
            raise ValueError("New axis provenance must use manual or opencv_planar_estimate")
        return self


class PartialDimensionsRequest(InventorySchema):
    """One or more manually updated axes of an existing complete dimension set."""

    length: DimensionValueCm | None = None
    width: DimensionValueCm | None = None
    height: DimensionValueCm | None = None

    @model_validator(mode="after")
    def require_axis_update(self) -> "PartialDimensionsRequest":
        if not self.model_fields_set:
            raise ValueError("At least one dimension axis is required")
        for axis in ("length", "width", "height"):
            if axis in self.model_fields_set and getattr(self, axis) is None:
                raise ValueError(f"{axis} cannot be null")
        return self


class CartonRecord(InventorySchema):
    carton_id: UUID
    source: Literal["yolo", "manual"]
    class_name: ClassName
    confidence: Confidence | None
    bounding_box: BoundingBox | None
    original_detection: OriginalDetection | None
    review_status: Literal["pending", "verified"]
    dimensions: PhysicalDimensions | None = None
    # Optional only for legacy records created before multi-image support.
    source_image_id: UUID | None = None

    @model_validator(mode="after")
    def validate_source_fields(self) -> "CartonRecord":
        if self.source == "manual":
            if self.confidence is not None or self.original_detection is not None:
                raise ValueError("Manual cartons cannot have YOLO confidence or original detections")
        elif self.confidence is None or self.bounding_box is None or self.original_detection is None:
            raise ValueError("YOLO cartons require confidence, a box, and the original detection")
        return self


class InventoryImageRecord(InventorySchema):
    """Immutable source-image metadata; image bytes remain outside the backend."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    image_id: UUID
    original_filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    model_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    inference_time_ms: FiniteFloat | None = Field(default=None, ge=0)
    # Derived by InventorySession validation/service refresh, never accepted as
    # authoritative input when a session is constructed.
    carton_count: int = Field(default=0, ge=0, le=MAX_CARTONS_PER_INVENTORY)

    @model_validator(mode="after")
    def validate_image_pixel_limit(self) -> "InventoryImageRecord":
        if self.image_width * self.image_height > MAX_IMAGE_PIXELS:
            raise ValueError("Image dimensions exceed the 40 megapixel limit")
        return self


class InventorySession(InventorySchema):
    inventory_id: UUID
    status: Literal["draft", "confirmed"]
    revision: int = Field(default=0, ge=0)
    confirmed_revision: int | None = Field(default=None, ge=0)
    model_name: str
    image_width: int
    image_height: int
    carton_count: int = Field(ge=0, le=MAX_CARTONS_PER_INVENTORY)
    cartons: list[CartonRecord] = Field(max_length=MAX_CARTONS_PER_INVENTORY)
    images: list[InventoryImageRecord] = Field(default_factory=list)
    primary_image_id: UUID | None = None

    @computed_field
    @property
    def image_count(self) -> int:
        """Number of source images currently associated with the session."""
        return len(self.images)

    @model_validator(mode="after")
    def validate_carton_count_and_ids(self) -> "InventorySession":
        if len(self.images) > MAX_IMAGES_PER_INVENTORY:
            raise ValueError(f"Inventory cannot contain more than {MAX_IMAGES_PER_INVENTORY} images")
        if self.carton_count != len(self.cartons):
            raise ValueError("carton_count must match cartons length")
        if self.status == "confirmed" and self.confirmed_revision != self.revision:
            raise ValueError("A confirmed inventory must be confirmed at its current revision")
        carton_ids = [carton.carton_id for carton in self.cartons]
        if len(set(carton_ids)) != len(carton_ids):
            raise ValueError("carton IDs must be unique within an inventory")

        image_ids = [image.image_id for image in self.images]
        if len(set(image_ids)) != len(image_ids):
            raise ValueError("image IDs must be unique within an inventory")
        if self.images:
            if self.primary_image_id is None or self.primary_image_id not in set(image_ids):
                raise ValueError("primary_image_id must reference an image in the inventory")
            primary = next(image for image in self.images if image.image_id == self.primary_image_id)
            if (self.model_name, self.image_width, self.image_height) != (
                primary.model_name, primary.image_width, primary.image_height
            ):
                raise ValueError("Legacy image fields must match the primary image")
            image_id_set = set(image_ids)
            counts = {image_id: 0 for image_id in image_ids}
            for carton in self.cartons:
                if carton.source_image_id is None or carton.source_image_id not in image_id_set:
                    raise ValueError("Every carton in a multi-image inventory must reference an existing image")
                counts[carton.source_image_id] += 1
                source_image = next(image for image in self.images if image.image_id == carton.source_image_id)
                if carton.bounding_box is not None and (
                    carton.bounding_box.x2 > source_image.image_width
                    or carton.bounding_box.y2 > source_image.image_height
                ):
                    raise ValueError("Carton bounding box must fit its source image")
            object.__setattr__(self, "images", [
                image.model_copy(update={"carton_count": counts[image.image_id]})
                for image in self.images
            ])
        elif self.primary_image_id is not None:
            raise ValueError("primary_image_id cannot be set when the legacy session has no image records")
        return self


class ImageDeletionResponse(InventorySchema):
    """Outcome of a safe image removal and any explicitly cascaded cartons."""

    deleted_image_id: UUID
    deleted_carton_ids: list[UUID]
    inventory: InventorySession


class CreateInventoryRequest(InventorySchema):
    """The YOLO portion of a successful detection or combined-analysis result."""

    source_detection: SourceDetectionResult


class AddCartonRequest(InventorySchema):
    class_name: ClassName = "Carton"
    bounding_box: BoundingBox | None = None
    source_image_id: UUID | None = None


class UpdateCartonRequest(InventorySchema):
    class_name: ClassName | None = None
    bounding_box: BoundingBox | None = None

    @model_validator(mode="after")
    def require_update_field(self) -> "UpdateCartonRequest":
        if not self.model_fields_set:
            raise ValueError("At least one editable field is required")
        if "class_name" in self.model_fields_set and self.class_name is None:
            raise ValueError("class_name cannot be null")
        return self

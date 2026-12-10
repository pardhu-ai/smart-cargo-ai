"""Strict request and response schemas for the future 3D packing engine.

All coordinates use centimetres and retain each carton's original L × W × H
orientation. These contracts describe packing geometry; they do not, by
themselves, certify that a load is physically safe to ship.
"""

from math import isclose
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool, model_validator

from inventory.schemas import (
    AxisProvenanceSet,
    DimensionValueCm,
    MAX_CARTONS_PER_INVENTORY,
)

MAX_CARTON_WEIGHT_KG = 20_000.0
MAX_CONTAINER_OR_SUPPORT_LOAD_KG = 100_000.0
CartonWeightKg = Annotated[FiniteFloat, Field(gt=0.0, le=MAX_CARTON_WEIGHT_KG)]
PayloadLimitKg = Annotated[
    FiniteFloat, Field(gt=0.0, le=MAX_CONTAINER_OR_SUPPORT_LOAD_KG)
]
NonNegativeFinite = Annotated[FiniteFloat, Field(ge=0.0)]
Percentage = Annotated[FiniteFloat, Field(ge=0.0, le=100.0)]
ScoreValue = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]


class OptimizationSchema(BaseModel):
    """Base schema that rejects misspelled or unsupported input fields."""

    model_config = ConfigDict(extra="forbid")


class ContainerSpecification(OptimizationSchema):
    """Custom internal container dimensions and optional payload limit."""

    internal_length_cm: DimensionValueCm = Field(
        description="Usable internal container length in centimetres; maximum 1000 cm."
    )
    internal_width_cm: DimensionValueCm = Field(
        description="Usable internal container width in centimetres; maximum 1000 cm."
    )
    internal_height_cm: DimensionValueCm = Field(
        description="Usable internal container height in centimetres; maximum 1000 cm."
    )
    maximum_payload_weight_kg: PayloadLimitKg | None = Field(
        default=None,
        description="Optional maximum cargo payload in kilograms. Missing means unknown, not unlimited.",
    )


class CartonPackingInput(OptimizationSchema):
    """A fully dimensioned carton and explicitly declared support properties."""

    carton_id: UUID = Field(description="Stable inventory carton identifier.")
    length_cm: DimensionValueCm = Field(description="Verified carton length in centimetres.")
    width_cm: DimensionValueCm = Field(description="Verified carton width in centimetres.")
    height_cm: DimensionValueCm = Field(description="Verified carton height in centimetres.")
    dimensions_verification_status: Literal["verified"] = Field(
        description="Optimization accepts only dimensions explicitly verified by the user."
    )
    weight_kg: CartonWeightKg | None = Field(
        default=None,
        description="Optional carton weight in kilograms; missing means unknown.",
    )
    maximum_supported_load_kg: PayloadLimitKg | None = Field(
        default=None,
        description=(
            "Optional maximum additional load this carton can support in kilograms. "
            "Missing means stacking on this carton is not validated."
        ),
    )
    support_eligible: StrictBool = Field(
        description=(
            "Required explicit declaration that this carton may support cartons above it. "
            "True alone is insufficient: load and other required support data must also be available."
        )
    )
    maximum_stacking_height_cm: DimensionValueCm | None = Field(
        default=None,
        description=(
            "Optional maximum vertical height of cartons stacked above this carton, in centimetres."
        ),
    )
    minimum_supported_base_area_percentage: Annotated[
        FiniteFloat, Field(gt=0.0, le=100.0)
    ] | None = Field(
        default=None,
        description=(
            "Optional minimum percentage of this carton's base area that must be supported "
            "by the surface below it. Missing means this support criterion is unknown."
        ),
    )


class PackingRequest(OptimizationSchema):
    """Container and verified cartons to pack using the balanced objective."""

    container: ContainerSpecification
    cartons: list[CartonPackingInput] = Field(max_length=MAX_CARTONS_PER_INVENTORY)
    objective: Literal["balanced"] = Field(
        default="balanced",
        description="Balance the fraction of cartons placed and volume utilization equally.",
    )

    @model_validator(mode="after")
    def validate_unique_ids_and_stack_height(self) -> "PackingRequest":
        carton_ids = [carton.carton_id for carton in self.cartons]
        if len(carton_ids) != len(set(carton_ids)):
            raise ValueError("Carton IDs must be unique within a packing request")
        for carton in self.cartons:
            if (
                carton.maximum_stacking_height_cm is not None
                and carton.maximum_stacking_height_cm > self.container.internal_height_cm
            ):
                raise ValueError(
                    "Maximum stacking height cannot exceed the container internal height"
                )
        return self


class PlacementResult(OptimizationSchema):
    """Axis-aligned placement retaining original carton dimensions and orientation."""

    carton_id: UUID
    x_cm: NonNegativeFinite = Field(description="Position from the container origin along length.")
    y_cm: NonNegativeFinite = Field(description="Position from the container origin along width.")
    z_cm: NonNegativeFinite = Field(description="Position from the container floor.")
    length_cm: DimensionValueCm
    width_cm: DimensionValueCm
    height_cm: DimensionValueCm
    weight_kg: CartonWeightKg | None = None
    orientation: Literal["original_no_rotation"] = Field(
        default="original_no_rotation",
        description="Carton is placed in its original L × W × H orientation without rotation.",
    )


class UnplacedCartonResult(OptimizationSchema):
    """Carton not included in the returned placements and the reason why."""

    carton_id: UUID
    reason_code: Literal[
        "container_too_small",
        "payload_limit_exceeded",
        "no_floor_space",
        "stacking_properties_missing",
        "support_capacity_exceeded",
        "stacking_height_exceeded",
        "insufficient_base_support",
        "no_feasible_placement",
    ]
    explanation: str = Field(min_length=1, max_length=500)


class PayloadUsage(OptimizationSchema):
    """Payload totals, with utilization present only when the limit is known."""

    weight_used_kg: NonNegativeFinite
    maximum_payload_weight_kg: PayloadLimitKg | None = None
    utilization_percentage: Percentage | None = None

    @model_validator(mode="after")
    def validate_payload_utilization(self) -> "PayloadUsage":
        if self.maximum_payload_weight_kg is None:
            if self.utilization_percentage is not None:
                raise ValueError("Payload utilization requires a known maximum payload")
            return self
        if self.weight_used_kg > self.maximum_payload_weight_kg:
            raise ValueError("Used payload cannot exceed the maximum payload in a packing result")
        expected = self.weight_used_kg / self.maximum_payload_weight_kg * 100.0
        if self.utilization_percentage is None or not isclose(
            self.utilization_percentage, expected, rel_tol=1e-4, abs_tol=0.05
        ):
            raise ValueError("Payload utilization must match the reported weights")
        return self


class BalancedScoreComponents(OptimizationSchema):
    """Normalized equal-weight score components for the balanced objective."""

    carton_count_score: ScoreValue = Field(
        description="Fraction of requested cartons placed, from 0 to 1."
    )
    volume_utilization_score: ScoreValue = Field(
        description="Container volume utilization as a 0-to-1 fraction."
    )
    balanced_score: ScoreValue = Field(
        description="Arithmetic mean of carton_count_score and volume_utilization_score."
    )

    @model_validator(mode="after")
    def validate_balanced_score(self) -> "BalancedScoreComponents":
        expected = (self.carton_count_score + self.volume_utilization_score) / 2.0
        if not isclose(self.balanced_score, expected, rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError("Balanced score must be the equal-weight mean of its components")
        return self


class PackingResponse(OptimizationSchema):
    """Packing placements and utilization metrics; no physical-safety guarantee."""

    container: ContainerSpecification
    placed_cartons: list[PlacementResult]
    unplaced_cartons: list[UnplacedCartonResult]
    total_carton_count: int = Field(ge=0, le=MAX_CARTONS_PER_INVENTORY)
    placed_carton_count: int = Field(ge=0, le=MAX_CARTONS_PER_INVENTORY)
    occupied_volume_cm3: NonNegativeFinite
    container_volume_cm3: FiniteFloat = Field(gt=0.0)
    volume_utilization_percentage: Percentage
    payload_usage: PayloadUsage | None = None
    score_components: BalancedScoreComponents
    safety_assessment: Literal["not_assessed", "partial_checks_only"] = "not_assessed"

    @model_validator(mode="after")
    def validate_packing_result(self) -> "PackingResponse":
        if self.placed_carton_count != len(self.placed_cartons):
            raise ValueError("placed_carton_count must match placed_cartons length")
        if self.total_carton_count != len(self.placed_cartons) + len(self.unplaced_cartons):
            raise ValueError("total_carton_count must match placed and unplaced carton counts")

        carton_ids = [
            carton.carton_id
            for carton in (*self.placed_cartons, *self.unplaced_cartons)
        ]
        if len(carton_ids) != len(set(carton_ids)):
            raise ValueError("A carton may appear only once in a packing response")

        container = self.container
        for placement in self.placed_cartons:
            if (
                placement.x_cm + placement.length_cm > container.internal_length_cm + 1e-6
                or placement.y_cm + placement.width_cm > container.internal_width_cm + 1e-6
                or placement.z_cm + placement.height_cm > container.internal_height_cm + 1e-6
            ):
                raise ValueError("Placed carton must fit within container bounds without rotation")

        for index, first in enumerate(self.placed_cartons):
            for second in self.placed_cartons[index + 1 :]:
                overlaps = (
                    first.x_cm < second.x_cm + second.length_cm
                    and second.x_cm < first.x_cm + first.length_cm
                    and first.y_cm < second.y_cm + second.width_cm
                    and second.y_cm < first.y_cm + first.width_cm
                    and first.z_cm < second.z_cm + second.height_cm
                    and second.z_cm < first.z_cm + first.height_cm
                )
                if overlaps:
                    raise ValueError("Placed carton volumes must not overlap")

        calculated_container_volume = (
            container.internal_length_cm
            * container.internal_width_cm
            * container.internal_height_cm
        )
        calculated_occupied_volume = sum(
            item.length_cm * item.width_cm * item.height_cm
            for item in self.placed_cartons
        )
        if not isclose(self.container_volume_cm3, calculated_container_volume, rel_tol=1e-6):
            raise ValueError("container_volume_cm3 must match the container dimensions")
        if not isclose(self.occupied_volume_cm3, calculated_occupied_volume, rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError("occupied_volume_cm3 must match the placed carton volumes")
        if self.occupied_volume_cm3 > self.container_volume_cm3 + 1e-6:
            raise ValueError("Occupied volume cannot exceed container volume")

        expected_utilization = self.occupied_volume_cm3 / self.container_volume_cm3 * 100.0
        if not isclose(
            self.volume_utilization_percentage,
            expected_utilization,
            rel_tol=1e-4,
            abs_tol=0.05,
        ):
            raise ValueError("Volume utilization must match the reported volumes")
        expected_count_score = (
            self.placed_carton_count / self.total_carton_count
            if self.total_carton_count
            else 1.0
        )
        if not isclose(
            self.score_components.carton_count_score,
            expected_count_score,
            rel_tol=1e-6,
            abs_tol=1e-6,
        ):
            raise ValueError("Carton count score must match the fraction placed")
        if not isclose(
            self.score_components.volume_utilization_score,
            expected_utilization / 100.0,
            rel_tol=1e-4,
            abs_tol=5e-4,
        ):
            raise ValueError("Volume score must match volume utilization")

        placed_weights_known = all(item.weight_kg is not None for item in self.placed_cartons)
        if self.placed_cartons and placed_weights_known:
            if self.payload_usage is None:
                raise ValueError("Payload usage is required when all placed carton weights are known")
            expected_weight = sum(item.weight_kg for item in self.placed_cartons)
            if not isclose(self.payload_usage.weight_used_kg, expected_weight, rel_tol=1e-6):
                raise ValueError("Payload usage must match the placed carton weights")
            if self.payload_usage.maximum_payload_weight_kg != container.maximum_payload_weight_kg:
                raise ValueError("Payload usage maximum must match the container specification")
        elif self.payload_usage is not None:
            raise ValueError("Payload usage cannot be calculated when a placed carton weight is unknown")
        return self


class CartonDimensionProvenanceResponse(OptimizationSchema):
    """Trusted per-axis dimension origin associated with an inventory carton."""

    carton_id: UUID
    axis_provenance: AxisProvenanceSet


class OptimizationApiResponse(OptimizationSchema):
    """Validated packing result and inventory-sourced dimension provenance."""

    packing: PackingResponse
    dimension_provenance: list[CartonDimensionProvenanceResponse]


__all__ = [
    "BalancedScoreComponents",
    "CartonPackingInput",
    "CartonDimensionProvenanceResponse",
    "ContainerSpecification",
    "MAX_CARTON_WEIGHT_KG",
    "MAX_CONTAINER_OR_SUPPORT_LOAD_KG",
    "PackingRequest",
    "PackingResponse",
    "OptimizationApiResponse",
    "PayloadUsage",
    "PlacementResult",
    "UnplacedCartonResult",
]

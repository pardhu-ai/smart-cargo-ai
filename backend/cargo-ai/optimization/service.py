"""Inventory-backed orchestration for the pure carton packing engine."""

from dataclasses import dataclass
from typing import Mapping
from uuid import UUID

from inventory.schemas import AxisProvenanceSet, CartonRecord, InventorySession
from inventory.service import InventoryAlreadyConfirmed, InventoryNotFound, InventoryService
from optimization.packer import pack_cartons
from optimization.schemas import (
    CartonPackingInput,
    ContainerSpecification,
    PackingRequest,
    PackingResponse,
)


class OptimizationInventoryNotFound(Exception):
    """The requested inventory does not exist in the current inventory store."""


class OptimizationInventoryNotConfirmed(Exception):
    """Packing may only be run from a confirmed inventory."""


@dataclass(frozen=True)
class CartonReadinessIssue:
    """Validation reasons for one carton that is not eligible for optimization."""

    carton_id: UUID
    reason_codes: tuple[str, ...]
    missing_axes: tuple[str, ...] = ()


class OptimizationInventoryNotReady(Exception):
    """One or more confirmed inventory cartons lack required review or dimensions."""

    def __init__(self, issues: list[CartonReadinessIssue]) -> None:
        super().__init__(issues)
        self.issues = tuple(issues)


class OptimizationInventoryStaleSnapshot(Exception):
    """The inventory changed while its packing plan was being calculated."""


@dataclass(frozen=True)
class CartonDimensionProvenance:
    """Trusted per-axis provenance copied from a verified inventory carton."""

    carton_id: UUID
    axis_provenance: AxisProvenanceSet


@dataclass(frozen=True)
class OptimizationServiceResult:
    """Packing response plus provenance report keyed to the original carton IDs."""

    packing_response: PackingResponse
    dimension_provenance: tuple[CartonDimensionProvenance, ...]

    @property
    def provenance_by_carton_id(self) -> Mapping[str, AxisProvenanceSet]:
        """Read-only lookup suitable for a future API response serializer."""
        return {
            str(record.carton_id): record.axis_provenance
            for record in self.dimension_provenance
        }


class OptimizationService:
    """Validate inventory readiness and pass trusted dimensions to the packer."""

    def __init__(self, inventory_service: InventoryService) -> None:
        self._inventory_service = inventory_service

    def optimize(
        self,
        inventory_id: UUID,
        container: ContainerSpecification | Mapping[str, object],
    ) -> OptimizationServiceResult:
        """Pack a confirmed inventory using only its verified carton records.

        The inventory model currently has no trusted carton weight or stacking
        metadata. Consequently this adapter leaves weight/load values unknown
        and opts cartons out of supporting other cartons. The pure packer may
        still use floor positions; it cannot infer load-bearing ability here.
        """
        container_spec = (
            container
            if isinstance(container, ContainerSpecification)
            else ContainerSpecification.model_validate(container)
        )

        try:
            inventory = self._inventory_service.get(inventory_id)
        except InventoryNotFound as error:
            raise OptimizationInventoryNotFound(
                "The inventory session does not exist."
            ) from error

        if inventory.status != "confirmed":
            raise OptimizationInventoryNotConfirmed(
                "Inventory must be confirmed before cargo optimization."
            )

        issues = _carton_readiness_issues(inventory)
        if issues:
            raise OptimizationInventoryNotReady(issues)

        carton_inputs: list[CartonPackingInput] = []
        provenance_records: list[CartonDimensionProvenance] = []
        for carton in inventory.cartons:
            # Readiness validation above guarantees these dimensions exist and
            # are verified. Their numeric validation was already performed by
            # PhysicalDimensions; do not duplicate its range checks here.
            dimensions = carton.dimensions
            assert dimensions is not None
            carton_inputs.append(
                CartonPackingInput(
                    carton_id=carton.carton_id,
                    length_cm=dimensions.length,
                    width_cm=dimensions.width,
                    height_cm=dimensions.height,
                    dimensions_verification_status="verified",
                    weight_kg=None,
                    maximum_supported_load_kg=None,
                    # The inventory schema has no validated support data. False
                    # means “not authorized to support in this optimization,”
                    # not a physical finding that the carton is weak.
                    support_eligible=False,
                    maximum_stacking_height_cm=None,
                    minimum_supported_base_area_percentage=None,
                )
            )
            if dimensions.axis_provenance is not None:
                provenance_records.append(
                    CartonDimensionProvenance(
                        carton_id=carton.carton_id,
                        axis_provenance=dimensions.axis_provenance.model_copy(deep=True),
                    )
                )

        packing_response = pack_cartons(
            PackingRequest(container=container_spec, cartons=carton_inputs)
        )
        try:
            self._inventory_service.assert_current_confirmation(
                inventory_id, inventory.revision
            )
        except InventoryAlreadyConfirmed as error:
            raise OptimizationInventoryStaleSnapshot(
                "Inventory changed while packing was being calculated. Confirm it again before packing."
            ) from error
        return OptimizationServiceResult(
            packing_response=packing_response,
            dimension_provenance=tuple(provenance_records),
        )


def _carton_readiness_issues(inventory: InventorySession) -> list[CartonReadinessIssue]:
    issues: list[CartonReadinessIssue] = []
    for carton in inventory.cartons:
        reasons: list[str] = []
        missing_axes: list[str] = []
        if carton.review_status != "verified":
            reasons.append("carton_review_not_verified")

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
                reasons.append("dimensions_not_verified")

        if reasons:
            issues.append(
                CartonReadinessIssue(
                    carton_id=carton.carton_id,
                    reason_codes=tuple(reasons),
                    missing_axes=tuple(missing_axes),
                )
            )
    return issues


__all__ = [
    "CartonDimensionProvenance",
    "CartonReadinessIssue",
    "OptimizationInventoryNotConfirmed",
    "OptimizationInventoryNotFound",
    "OptimizationInventoryNotReady",
    "OptimizationInventoryStaleSnapshot",
    "OptimizationService",
    "OptimizationServiceResult",
]

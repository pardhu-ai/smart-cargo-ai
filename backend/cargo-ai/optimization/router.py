"""HTTP API for inventory-backed cargo optimization."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from optimization.schemas import (
    CartonDimensionProvenanceResponse,
    ContainerSpecification,
    OptimizationApiResponse,
)
from optimization.service import (
    OptimizationInventoryNotConfirmed,
    OptimizationInventoryNotFound,
    OptimizationInventoryNotReady,
    OptimizationInventoryStaleSnapshot,
    OptimizationService,
)

router = APIRouter(prefix="/api/v1/optimization", tags=["optimization"])


def _service(request: Request) -> OptimizationService:
    service = getattr(request.app.state, "optimization_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Optimization service is unavailable.")
    return service


@router.post(
    "/inventory/{inventory_id}/pack",
    response_model=OptimizationApiResponse,
)
def optimize_inventory(
    inventory_id: UUID,
    container: ContainerSpecification,
    request: Request,
) -> OptimizationApiResponse:
    """Pack trusted, confirmed inventory cartons into the supplied container."""
    try:
        result = _service(request).optimize(inventory_id, container)
    except OptimizationInventoryNotFound as error:
        raise HTTPException(status_code=404, detail="Inventory session not found.") from error
    except OptimizationInventoryNotConfirmed as error:
        raise HTTPException(
            status_code=409,
            detail="Inventory must be confirmed before cargo optimization.",
        ) from error
    except OptimizationInventoryNotReady as error:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Every carton must have verified review and complete, verified dimensions.",
                "carton_failures": [
                    {
                        "carton_id": str(issue.carton_id),
                        "reason_codes": list(issue.reason_codes),
                        "missing_axes": list(issue.missing_axes),
                    }
                    for issue in error.issues
                ],
            },
        ) from error
    except OptimizationInventoryStaleSnapshot as error:
        raise HTTPException(
            status_code=409,
            detail="Inventory changed while packing was being calculated. Confirm it again before packing.",
        ) from error

    return OptimizationApiResponse(
        packing=result.packing_response,
        dimension_provenance=[
            CartonDimensionProvenanceResponse(
                carton_id=record.carton_id,
                axis_provenance=record.axis_provenance,
            )
            for record in result.dimension_provenance
        ],
    )


__all__ = ["optimize_inventory", "router"]

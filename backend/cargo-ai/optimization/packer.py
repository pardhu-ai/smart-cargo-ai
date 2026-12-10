"""Deterministic, conservative 3D carton-packing heuristic.

This module has no FastAPI, database, or inventory-service dependencies. It
uses fixed-orientation cartons and a greedy extreme-point heuristic; its output
is not a globally optimal solution or a complete physical-safety certificate.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isclose
from typing import Iterable

from optimization.schemas import (
    BalancedScoreComponents,
    CartonPackingInput,
    PackingRequest,
    PackingResponse,
    PayloadUsage,
    PlacementResult,
    UnplacedCartonResult,
)

COORDINATE_EPSILON_CM = 1e-7
WEIGHT_EPSILON_KG = 1e-9


@dataclass(frozen=True)
class _Placed:
    """Internal axis-aligned placement in original carton orientation."""

    item: CartonPackingInput
    x: float
    y: float
    z: float

    @property
    def x2(self) -> float:
        return self.x + self.item.length_cm

    @property
    def y2(self) -> float:
        return self.y + self.item.width_cm

    @property
    def z2(self) -> float:
        return self.z + self.item.height_cm

    @property
    def volume_cm3(self) -> float:
        return self.item.length_cm * self.item.width_cm * self.item.height_cm


@dataclass
class _PackingAttempt:
    placed: list[_Placed]
    unplaced: dict[str, str]
    parents: dict[str, tuple[str, ...]]
    load_above_kg: dict[str, float]
    highest_stack_top_cm: dict[str, float]


def pack_cartons(request: PackingRequest) -> PackingResponse:
    """Pack verified cartons deterministically using a balanced greedy heuristic.

    Four stable item orderings are tried (volume descending/ascending, largest
    side descending, and carton ID). The arrangement with the highest equal-
    weight mean of carton-count ratio and volume utilization wins. Ties prefer
    more cartons, then more occupied volume, then a canonical placement tuple.

    Candidate points are the origin, floor-level combinations of existing
    carton boundaries, and corners on existing top faces. Candidates are
    examined in bottom-left-back order (lowest Z, then lowest Y, then lowest X).
    Cartons are never rotated.
    """
    if not isinstance(request, PackingRequest):
        request = PackingRequest.model_validate(request)

    attempts = [
        _pack_in_order(request, ordering)
        for ordering in _item_orderings(request.cartons)
    ]
    winner = min(attempts, key=lambda attempt: _attempt_sort_key(attempt, request))
    return _to_response(request, winner)


def _item_orderings(
    cartons: list[CartonPackingInput],
) -> list[list[CartonPackingInput]]:
    by_id = lambda item: str(item.carton_id)
    volume = lambda item: item.length_cm * item.width_cm * item.height_cm
    largest_side = lambda item: max(item.length_cm, item.width_cm, item.height_cm)
    return [
        sorted(cartons, key=lambda item: (-volume(item), -largest_side(item), by_id(item))),
        sorted(cartons, key=lambda item: (volume(item), largest_side(item), by_id(item))),
        sorted(cartons, key=lambda item: (-largest_side(item), -volume(item), by_id(item))),
        sorted(cartons, key=by_id),
    ]


def _pack_in_order(
    request: PackingRequest,
    cartons: Iterable[CartonPackingInput],
) -> _PackingAttempt:
    container = request.container
    placements: list[_Placed] = []
    unplaced: dict[str, str] = {}
    parents: dict[str, tuple[str, ...]] = {}
    load_above: dict[str, float] = {}
    stack_tops: dict[str, float] = {}
    placed_weight = 0.0

    for item in cartons:
        reason, candidate, supporters = _choose_position(
            item,
            placements,
            parents,
            load_above,
            stack_tops,
            container.internal_length_cm,
            container.internal_width_cm,
            container.internal_height_cm,
        )
        if reason is not None:
            unplaced[str(item.carton_id)] = reason
            continue

        assert candidate is not None
        if (
            container.maximum_payload_weight_kg is not None
            and item.weight_kg is not None
            and placed_weight + item.weight_kg
            > container.maximum_payload_weight_kg + WEIGHT_EPSILON_KG
        ):
            unplaced[str(item.carton_id)] = "payload_limit_exceeded"
            continue

        placed = _Placed(item=item, x=candidate[0], y=candidate[1], z=candidate[2])
        placements.append(placed)
        item_id = str(item.carton_id)
        parents[item_id] = tuple(str(support.item.carton_id) for support in supporters)
        load_above[item_id] = 0.0
        stack_tops[item_id] = placed.z2
        if item.weight_kg is not None:
            placed_weight += item.weight_kg

        if supporters:
            # Conservative load distribution: count the entire added carton
            # weight against every supporting branch. Without centre-of-mass,
            # stiffness, or contact-pressure data, no fractional load share is
            # assumed. Each direct branch must bear the full carton weight;
            # shared ancestors receive the carton mass once after branches
            # converge in the support graph.
            assert item.weight_kg is not None
            affected = _support_ancestors(supporters, parents, placements)
            for support in affected:
                support_id = str(support.item.carton_id)
                load_above[support_id] += item.weight_kg
                stack_tops[support_id] = max(stack_tops[support_id], placed.z2)

    return _PackingAttempt(placements, unplaced, parents, load_above, stack_tops)


def _choose_position(
    item: CartonPackingInput,
    placed: list[_Placed],
    parents: dict[str, tuple[str, ...]],
    load_above_kg: dict[str, float],
    highest_stack_top_cm: dict[str, float],
    container_length: float,
    container_width: float,
    container_height: float,
) -> tuple[str | None, tuple[float, float, float] | None, list[_Placed]]:
    if (
        item.length_cm > container_length
        or item.width_cm > container_width
        or item.height_cm > container_height
    ):
        return "container_too_small", None, []

    failures: set[str] = set()
    for x, y, z in _candidate_points(placed):
        if (
            x + item.length_cm > container_length + COORDINATE_EPSILON_CM
            or y + item.width_cm > container_width + COORDINATE_EPSILON_CM
            or z + item.height_cm > container_height + COORDINATE_EPSILON_CM
        ):
            continue
        if any(_overlaps(x, y, z, item, other) for other in placed):
            continue

        if isclose(z, 0.0, abs_tol=COORDINATE_EPSILON_CM):
            return None, (x, y, 0.0), []

        valid, reason, supporters = _validate_elevated_position(
            item,
            x,
            y,
            z,
            placed,
            parents,
            load_above_kg,
            highest_stack_top_cm,
        )
        if valid:
            return None, (x, y, z), supporters
        if reason:
            failures.add(reason)

    for reason in (
        "support_capacity_exceeded",
        "stacking_height_exceeded",
        "insufficient_base_support",
        "stacking_properties_missing",
    ):
        if reason in failures:
            return reason, None, []
    return "no_floor_space", None, []


def _candidate_points(placed: list[_Placed]) -> list[tuple[float, float, float]]:
    """Generate a bounded deterministic set of extreme points from box corners."""
    points: set[tuple[float, float, float]] = {(0.0, 0.0, 0.0)}
    for box in placed:
        # All box corners are extreme points. Top corners permit supported
        # placement; bottom/floor corners help fill concave floor gaps.
        for x in (box.x, box.x2):
            for y in (box.y, box.y2):
                points.add((x, y, box.z2))
                points.add((x, y, box.z))
    return sorted(points, key=lambda point: (point[2], point[1], point[0]))


def _overlaps(
    x: float,
    y: float,
    z: float,
    item: CartonPackingInput,
    other: _Placed,
) -> bool:
    """Return true only for positive-volume intersection; face contact is allowed."""
    return (
        x < other.x2
        and x + item.length_cm > other.x
        and y < other.y2
        and y + item.width_cm > other.y
        and z < other.z2
        and z + item.height_cm > other.z
    )


def _validate_elevated_position(
    item: CartonPackingInput,
    x: float,
    y: float,
    z: float,
    placed: list[_Placed],
    parents: dict[str, tuple[str, ...]],
    load_above_kg: dict[str, float],
    highest_stack_top_cm: dict[str, float],
) -> tuple[bool, str | None, list[_Placed]]:
    if (
        item.minimum_supported_base_area_percentage is None
        or item.weight_kg is None
    ):
        return False, "stacking_properties_missing", []

    base_area = item.length_cm * item.width_cm
    supporters: list[_Placed] = []
    support_area = 0.0
    for support in placed:
        if not isclose(support.z2, z, abs_tol=COORDINATE_EPSILON_CM):
            continue
        overlap_x = max(0.0, min(x + item.length_cm, support.x2) - max(x, support.x))
        overlap_y = max(0.0, min(y + item.width_cm, support.y2) - max(y, support.y))
        area = overlap_x * overlap_y
        if area <= 0.0:
            continue
        supporters.append(support)
        support_area += area

    required_area = (
        base_area * item.minimum_supported_base_area_percentage / 100.0
    )
    if not supporters or support_area + COORDINATE_EPSILON_CM < required_area:
        return False, "insufficient_base_support", supporters

    for support in supporters:
        if not support.item.support_eligible or support.item.maximum_supported_load_kg is None:
            return False, "stacking_properties_missing", supporters

    affected = _support_ancestors(supporters, parents, placed)
    for support in affected:
        support_id = str(support.item.carton_id)
        if support.item.maximum_supported_load_kg is None or not support.item.support_eligible:
            return False, "stacking_properties_missing", supporters
        next_load = load_above_kg[support_id] + item.weight_kg
        if next_load > support.item.maximum_supported_load_kg + WEIGHT_EPSILON_KG:
            return False, "support_capacity_exceeded", supporters
        if support.item.maximum_stacking_height_cm is not None:
            stack_height = max(highest_stack_top_cm[support_id], z + item.height_cm) - support.z2
            if stack_height > support.item.maximum_stacking_height_cm + COORDINATE_EPSILON_CM:
                return False, "stacking_height_exceeded", supporters

    return True, None, supporters


def _support_ancestors(
    direct_supports: list[_Placed],
    parents: dict[str, tuple[str, ...]],
    placed: list[_Placed],
) -> list[_Placed]:
    """Return direct supports and their transitive load-bearing ancestors once each."""
    by_id = {str(box.item.carton_id): box for box in direct_supports}
    placement_lookup = {str(box.item.carton_id): box for box in placed}
    stack = list(by_id)
    while stack:
        current = stack.pop()
        for parent_id in parents.get(current, ()):
            if parent_id not in by_id:
                parent = placement_lookup.get(parent_id)
                if parent is not None:
                    by_id[parent_id] = parent
                    stack.append(parent_id)
    return list(by_id.values())


def _attempt_sort_key(attempt: _PackingAttempt, request: PackingRequest) -> tuple:
    total = len(request.cartons)
    placed_count = len(attempt.placed)
    occupied = sum(box.volume_cm3 for box in attempt.placed)
    container_volume = (
        request.container.internal_length_cm
        * request.container.internal_width_cm
        * request.container.internal_height_cm
    )
    count_score = placed_count / total if total else 1.0
    volume_score = occupied / container_volume
    balanced_score = (count_score + volume_score) / 2.0
    signature = tuple(
        sorted(
            (
                str(box.item.carton_id),
                box.x,
                box.y,
                box.z,
            )
            for box in attempt.placed
        )
    )
    # min() with negated scores chooses the best objective metrics, then the
    # lexically smallest stable placement signature.
    return -balanced_score, -placed_count, -occupied, signature


def _to_response(request: PackingRequest, attempt: _PackingAttempt) -> PackingResponse:
    container = request.container
    container_volume = (
        container.internal_length_cm
        * container.internal_width_cm
        * container.internal_height_cm
    )
    occupied_volume = sum(box.volume_cm3 for box in attempt.placed)
    utilization = occupied_volume / container_volume * 100.0
    placed = sorted(attempt.placed, key=lambda box: str(box.item.carton_id))
    placed_results = [
        PlacementResult(
            carton_id=box.item.carton_id,
            x_cm=box.x,
            y_cm=box.y,
            z_cm=box.z,
            length_cm=box.item.length_cm,
            width_cm=box.item.width_cm,
            height_cm=box.item.height_cm,
            weight_kg=box.item.weight_kg,
            orientation="original_no_rotation",
        )
        for box in placed
    ]
    unplaced_by_id = {str(item.carton_id): item for item in request.cartons}
    unplaced_results = [
        UnplacedCartonResult(
            carton_id=unplaced_by_id[carton_id].carton_id,
            reason_code=reason,
            explanation=_reason_explanation(reason),
        )
        for carton_id, reason in sorted(attempt.unplaced.items())
    ]

    payload_usage = None
    if placed and all(box.item.weight_kg is not None for box in placed):
        total_weight = sum(box.item.weight_kg for box in placed)
        max_payload = container.maximum_payload_weight_kg
        payload_usage = PayloadUsage(
            weight_used_kg=total_weight,
            maximum_payload_weight_kg=max_payload,
            utilization_percentage=(total_weight / max_payload * 100.0 if max_payload else None),
        )

    total_count = len(request.cartons)
    placed_count = len(placed_results)
    count_score = placed_count / total_count if total_count else 1.0
    volume_score = occupied_volume / container_volume
    scores = BalancedScoreComponents(
        carton_count_score=count_score,
        volume_utilization_score=volume_score,
        balanced_score=(count_score + volume_score) / 2.0,
    )
    return PackingResponse(
        container=container,
        placed_cartons=placed_results,
        unplaced_cartons=unplaced_results,
        total_carton_count=total_count,
        placed_carton_count=placed_count,
        occupied_volume_cm3=occupied_volume,
        container_volume_cm3=container_volume,
        volume_utilization_percentage=utilization,
        payload_usage=payload_usage,
        score_components=scores,
        safety_assessment="partial_checks_only",
    )


def _reason_explanation(code: str) -> str:
    return {
        "container_too_small": "The carton dimensions do not fit the container in the original orientation.",
        "payload_limit_exceeded": "Adding this carton would exceed the configured payload limit.",
        "no_floor_space": "No collision-free floor position is available, and no validated elevated position was found.",
        "stacking_properties_missing": "Elevated placement requires explicit support eligibility, load capacity, a support-area threshold, and known carton weight.",
        "support_capacity_exceeded": "The carton would exceed the declared support capacity of one or more supporting cartons.",
        "stacking_height_exceeded": "The placement would exceed a declared maximum stacking height.",
        "insufficient_base_support": "Available coplanar support area is below the carton's declared minimum.",
        "no_feasible_placement": "No placement satisfied the configured geometric and support constraints.",
    }[code]


__all__ = ["pack_cartons"]

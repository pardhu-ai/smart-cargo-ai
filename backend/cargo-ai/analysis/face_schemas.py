"""Strict schemas for unverified Groq carton-face suggestions."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

NormalizedCoordinate = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]
CandidateConfidence = Literal["low", "medium", "high"]
ModelUncertainty = Literal[
    "partial_occlusion",
    "blur",
    "perspective_distortion",
    "cropped_edge",
    "ambiguous_face",
    "low_resolution",
    "other",
]


class StrictFaceSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NormalizedPoint(StrictFaceSchema):
    x: NormalizedCoordinate
    y: NormalizedCoordinate


class GroqFaceCandidate(StrictFaceSchema):
    face_type: Literal["front", "side", "top", "unknown"]
    corners_normalized: tuple[NormalizedPoint, NormalizedPoint, NormalizedPoint, NormalizedPoint] | None
    confidence: CandidateConfidence
    explanation: Annotated[str, Field(max_length=300)]
    uncertainty_flags: list[ModelUncertainty] = Field(max_length=8)


class GroqReferenceCandidate(StrictFaceSchema):
    marker_type: Annotated[str, Field(min_length=1, max_length=80)]
    visible_text: Annotated[str, Field(max_length=200)] | None
    corners_normalized: tuple[NormalizedPoint, NormalizedPoint, NormalizedPoint, NormalizedPoint] | None
    confidence: CandidateConfidence
    explanation: Annotated[str, Field(max_length=300)]
    uncertainty_flags: list[ModelUncertainty] = Field(max_length=8)


class GroqFaceSuggestionPayload(StrictFaceSchema):
    face_candidates: list[GroqFaceCandidate] = Field(max_length=8)
    reference_candidates: list[GroqReferenceCandidate] = Field(max_length=8)
    limitations: list[Annotated[str, Field(max_length=300)]] = Field(max_length=12)

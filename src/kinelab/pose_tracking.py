"""Ordered image observations for one actor, with explicit gaps."""

from typing import Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .media import Media
from .pairing import Identifier


class Detection(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    xy: tuple[FiniteFloat, FiniteFloat]
    confidence: FiniteFloat | None = Field(ge=0, le=1)


class Track(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    media: Media
    provider: Identifier
    actor: Identifier
    points: tuple[Detection | None, ...]

    @model_validator(mode="after")
    def complete_map(self) -> Self:
        if len(self.points) != len(self.media.joints):
            raise ValueError("incomplete_track")
        return self

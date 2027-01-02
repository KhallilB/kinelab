"""Reopen host-approved films by revision and cite frames on their source clock."""

import hashlib
from collections.abc import Callable
from fractions import Fraction
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

from ..event_list import EventList
from ..workspace import Key

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Prediction(BaseModel, frozen=True, strict=True, extra="forbid"):
    first_frame: int = Field(ge=0)
    checkpoint_sha256: Digest
    movie_sha256: Digest


class RolloutPrediction(BaseModel, frozen=True, strict=True, extra="forbid"):
    first_frame: int = Field(ge=0)
    checkpoint_sha256: Digest
    rollout_sha256: Digest
    run_ref: Digest


class SamplePrediction(RolloutPrediction):
    sample_only: Literal[True]


class Film(BaseModel, frozen=True, strict=True, extra="forbid", revalidate_instances="always"):
    """The host supplies display-safe text and verifies access and bytes on every read."""

    play_id: Key
    title: str
    description: str
    source_sha256: Digest
    evidence_revision: Digest
    frames: int = Field(gt=0)
    fps: Fraction
    events: EventList
    finding: str
    prediction: Prediction | SamplePrediction | RolloutPrediction | None = None

    @model_validator(mode="after")
    def same_clock(self) -> Self:
        if self.events.window.recording_id != self.play_id or self.fps <= 0:
            raise ValueError("wrong_recording")
        if self.prediction and self.prediction.first_frame >= self.frames:
            raise ValueError("missing_prediction")
        for s in self.events.samples:
            if (
                not 0 <= s.displayed_sample < self.frames
                or s.seconds * self.fps != s.displayed_sample
            ):
                raise ValueError("wrong_clock")
        return self

    @property
    def review_ref(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    @property
    def viewer(self) -> str:
        return f"{self.play_id}-{self.review_ref[:16]}.html"


class FilmReview:
    """One selection per connection. Reopening is explicit across connections."""

    def __init__(self, resolve: Callable[[str], Film | None], *, project: str):
        self.project = project
        self.resolve = resolve
        self._authorize: Callable[[], None] | None = None
        self.selected: tuple[str, str] | None = None

    def bind_access(self, authorize: Callable[[], None]) -> None:
        if self._authorize is not None:
            raise ValueError("already_bound")
        self._authorize = authorize

    def clear(self) -> dict:
        self.selected = None
        return {"status": "unavailable", "next": "Reopen the play with its current reference."}

    def load(self, key: str) -> Film | None:
        try:
            if self._authorize is not None:
                self._authorize()
            film = Film.model_validate(self.resolve(key))
            if film.play_id == key and (film.events.window.project == self.project):
                return film
        except Exception:  # noqa: BLE001
            # Host diagnostics can contain private paths.
            return None
        return None

    def open_play(self, play_id: str, review_ref: str | None = None) -> dict:
        self.selected = None
        film = self.load(play_id)
        if not film or (review_ref is not None and review_ref != film.review_ref):
            return self.clear()
        self.selected = (play_id, film.review_ref)
        return {
            "status": "ready",
            "play_id": play_id,
            "review_ref": film.review_ref,
            "title": film.title,
            "viewer": film.viewer,
            "mode": "comparison" if film.prediction else "source_only",
            "first_prediction": film.prediction.first_frame if film.prediction else None,
            "fps": str(film.fps),
            "frames": film.frames,
            "question": "Watch at 1×. What did you notice about the movement?",
        }

    def _current(self, ref: str) -> Film | None:
        if self.selected and self.selected[1] == ref:
            film = self.load(self.selected[0])
            if film and film.review_ref == ref:
                return film
        return None

    def inspect_play(self, review_ref: str) -> dict:
        film = self._current(review_ref)
        if not film:
            return self.clear()
        return {"status": "ready", "review_ref": review_ref, **film.model_dump(mode="json")}

    def cite_moment(self, review_ref: str, frame: int) -> dict:
        film = self._current(review_ref)
        if not film or type(frame) is not int or not 0 <= frame < film.frames:
            return self.clear()
        return self.citation(film, frame)

    @staticmethod
    def citation(film: Film, frame: int) -> dict:
        sample = next((s for s in film.events.samples if s.displayed_sample == frame), None)
        if (
            isinstance(film.prediction, SamplePrediction)
            and frame != film.prediction.first_frame
        ):
            return {"status": "unavailable", "next": "Open the verified sample."}
        stage = "source"
        if film.prediction:
            stage = "opening" if frame < film.prediction.first_frame else "prediction"
        return {
            "status": "ready",
            "play_id": film.play_id,
            "review_ref": film.review_ref,
            "viewer": f"{film.viewer}#frame={frame}",
            "stage": stage,
            "frame": frame,
            "seconds": str(frame / film.fps),
            "sample": sample.model_dump(mode="json") if sample else None,
        }

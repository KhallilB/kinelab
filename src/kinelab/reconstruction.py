"""Run host-selected providers without publishing intermediate results."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, FiniteFloat, model_validator

from .media import Decoded, Media
from .pairing import Identifier
from .pose_tracking import Track
from .profile_motion import Pose
from .projects import ProjectSession, ProviderGrant, Selection


class Reconstruction(
    BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
):
    track: Track
    provider: Identifier
    positions: tuple[tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None, ...]

    @model_validator(mode="after")
    def complete_map(self) -> Self:
        if len(self.positions) != len(self.track.points):
            raise ValueError("incomplete_reconstruction")
        return self

    @property
    def pose(self) -> Pose:
        media = self.track.media
        return Pose(
            tick=media.reference.frame,
            positions={
                name: xyz
                for name, xyz, detection in zip(
                    media.joints, self.positions, self.track.points, strict=True
                )
                if xyz is not None and detection is not None
            },
        )


def _validated[T: BaseModel](model: type[T], value: object) -> T:
    if type(value) is not model:
        raise ValueError("invalid_provider_input_or_output")
    return model.model_validate(value.model_dump(warnings="error"))


@dataclass(frozen=True)
class Approval:
    """Host-owned binding. Replace this object on any grant or callback change."""

    grant: ProviderGrant
    media: Media
    actor: str
    decoder_id: str
    decode: Callable[[bytes], Decoded]
    tracker_id: str
    track: Callable[[Media, Decoded], Track]
    solver_id: str
    solve: Callable[[Track], Reconstruction]


class MotionHost:
    def __init__(
        self,
        session: ProjectSession,
        selected: Selection,
        current: Callable[[], Approval | None],
    ):
        self._session = session
        self._selected = selected
        self._current = current
        self._accepted: tuple[Approval, Reconstruction] | None = None

    def _check(self, approved: Approval) -> None:
        selected = self._selected
        ref = approved.media.reference
        if (
            self._current() is not approved
            or selected.capability != "motion"
            or ref.project != selected.project
            or not selected.extensions
            or ref.skeleton != selected.extensions.rig
        ):
            raise PermissionError("unavailable")
        for name in (approved.decoder_id, approved.tracker_id, approved.solver_id):
            self._session.provider(selected, name, approved=approved.grant)

    @property
    def last(self) -> Reconstruction | None:
        if self._accepted is None:
            return None
        approved, result = self._accepted
        self._check(approved)
        return result

    def dependencies(self) -> tuple[str, ...]:
        if self._accepted is None:
            raise PermissionError("unavailable")
        approved, _ = self._accepted
        self._check(approved)
        return (
            self._selected.policy_version,
            approved.decoder_id,
            approved.tracker_id,
            approved.solver_id,
        )

    def reconstruct(self, data: bytes) -> Reconstruction:
        approved = self._current()
        if approved is None:
            raise PermissionError("unavailable")
        self._check(approved)
        source = _validated(Media, approved.media)
        source.verify(data)
        decoded = _validated(Decoded, approved.decode(data))
        if (
            decoded.reference != source.reference
            or decoded.joints != source.joints
            or len(decoded.frames) != source.frames
            or decoded.actor != approved.actor
        ):
            raise ValueError("stale_decode")
        self._check(approved)
        observed = _validated(Track, approved.track(source, decoded))
        if (
            observed.media != source
            or observed.actor != approved.actor
            or observed.provider != approved.tracker_id
        ):
            raise ValueError("stale_track")
        frame = decoded.frames[source.reference.frame]
        for joint, detection in zip(frame, observed.points, strict=True):
            if joint is None and detection is not None:
                raise ValueError("fabricated_detection")
        self._check(approved)
        result = _validated(Reconstruction, approved.solve(observed))
        if result.track != observed or result.provider != approved.solver_id:
            raise ValueError("stale_reconstruction")
        self._check(approved)
        self._accepted = approved, result
        return result

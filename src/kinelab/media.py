"""One host-approved sample and its ordered source-to-joint map."""

from fractions import Fraction
from hashlib import sha256
from typing import Literal, Self

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from .motion_reference import MotionReference, VersionedKey
from .pairing import Digest, Identifier


class Media(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    reference: MotionReference
    source_sha256: Digest
    frames: int = Field(gt=0)
    joints: tuple[Identifier, ...]

    @model_validator(mode="after")
    def valid_sample(self) -> Self:
        if self.reference.frame >= self.frames:
            raise ValueError("missing_frame")
        if not self.joints or len(set(self.joints)) != len(self.joints):
            raise ValueError("invalid_joint_map")
        return self

    @property
    def seconds(self) -> Fraction:
        clock = self.reference.timebase
        return Fraction(self.reference.frame * clock.numerator, clock.denominator)

    def verify(self, data: bytes) -> None:
        if (
            type(data) is not bytes
            or not data
            or sha256(data).hexdigest() != self.source_sha256
        ):
            raise ValueError("source_mismatch")


class Decoded(BaseModel, strict=True, frozen=True, extra="forbid", hide_input_in_errors=True):
    reference: MotionReference
    actor: Identifier
    joints: tuple[Identifier, ...]
    frames: tuple[tuple[tuple[FiniteFloat, FiniteFloat, FiniteFloat] | None, ...], ...] = Field(
        min_length=1
    )

    @model_validator(mode="after")
    def rectangular(self) -> Self:
        if (
            not self.joints
            or len(set(self.joints)) != len(self.joints)
            or any(len(row) != len(self.joints) for row in self.frames)
        ):
            raise ValueError("invalid_decoded_map")
        return self


class JointAdapter(BaseModel, strict=True, frozen=True, extra="forbid"):
    """The host supplies ordered names for both rigs, including their shared landmarks."""

    source_space: Literal["y-up", "z-up"]
    target_space: Literal["y-up", "z-up"]
    source_rig: VersionedKey
    source_order: tuple[Identifier, ...]
    target_rig: VersionedKey
    target_order: tuple[Identifier, ...]

    def __call__(self, data: bytes) -> Decoded:
        clip = Decoded.model_validate_json(data)
        ref = clip.reference
        if (
            ref.skeleton != self.source_rig
            or clip.joints != self.source_order
            or len(clip.joints) not in (16, 23)
            or len(self.target_order) not in (16, 23)
            or not set(self.target_order).issubset(clip.joints)
        ):
            raise ValueError("wrong_joint_map")
        indices = tuple(clip.joints.index(name) for name in self.target_order)
        space = ref.space
        if space != self.source_space:
            raise ValueError("wrong_axes")
        convert = space != self.target_space

        def project(point):
            if point is None or not convert:
                return point
            x, y, z = point
            return (x, -z, y) if space == "y-up" else (x, z, -y)

        return Decoded(
            reference=ref.model_copy(
                update={"skeleton": self.target_rig, "space": self.target_space}
            ),
            actor=clip.actor,
            joints=self.target_order,
            frames=tuple(tuple(project(row[i]) for i in indices) for row in clip.frames),
        )

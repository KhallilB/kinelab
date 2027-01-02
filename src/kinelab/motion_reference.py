"""Identity of one sample on a fixed-rate motion timeline."""

from typing import Annotated

from pydantic import BaseModel, Field

from .observed_motion import LengthUnit, Timebase
from .pairing import Identifier
from .workspace import Key

VersionedKey = Annotated[Key, Field(pattern=r"^[a-z][a-z0-9-]*-v[1-9][0-9]*$")]


class MotionReference(
    BaseModel, revalidate_instances="always", strict=True, frozen=True, extra="forbid"
):
    """Frame is the zero-based tick index in the source revision."""

    project: Key
    source_id: Identifier
    sequence_id: Identifier
    skeleton: VersionedKey
    revision: Identifier
    timebase: Timebase
    units: LengthUnit
    frame: int = Field(ge=0)
    space: Identifier

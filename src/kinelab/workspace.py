from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

DisplayLabel = Annotated[str, Field(pattern=r"^[^\p{C}\p{Zl}\p{Zp}]{1,64}$")]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
Capability = Literal[
    "assets",
    "timeline",
    "scenarios",
    "comparison",
    "research",
    "coverage",
    "events",
    "perception",
    "readability",
]

SECTIONS = {
    "library": "assets",
    "studio": "timeline",
    "scenarios": "scenarios",
    "experiments": "comparison",
}


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: Key
    label: DisplayLabel
    capability: Capability


class Workspace(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal["workspace-v1"] = Field(alias="schema")
    project: Key
    capabilities: list[Capability]
    reviews: list[Review]

    @model_validator(mode="after")
    def check_declarations(self) -> Self:
        enabled = set(self.capabilities)
        if len(enabled) != len(self.capabilities):
            raise ValueError("duplicate capability")
        if len({r.id for r in self.reviews}) != len(self.reviews):
            raise ValueError("duplicate review")
        if any(r.capability not in enabled or not r.label.strip() for r in self.reviews):
            raise ValueError("unavailable review")
        return self

    def preview(self) -> dict:
        sections = ["overview"]
        sections.extend(name for name, cap in SECTIONS.items() if cap in self.capabilities)
        if self.reviews:
            sections.append("reviews")
        if "research" in self.capabilities:
            sections.append("research")
        return {
            **self.model_dump(by_alias=True),
            "mode": "preview",
            "sections": sections,
            "operations": [],
        }

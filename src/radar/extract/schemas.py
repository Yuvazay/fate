"""Pydantic schemas the LLM must return for extraction. Invalid output is rejected/repaired."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Status = Literal["found", "not_disclosed", "not_found", "ambiguous"]


class ExtractedItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    field_name: str
    status: Status
    value: str | None = None
    unit: str | None = None
    page: int | None = Field(default=None, ge=1)
    quote: str | None = Field(default=None, max_length=300)
    fiscal_year: str | None = None
    reason: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _consistent(self) -> ExtractedItem:
        if self.status == "found":
            missing = [k for k in ("value", "page", "quote") if not getattr(self, k)]
            if missing:
                raise ValueError(f"status 'found' requires {', '.join(missing)}")
        elif self.status in ("not_found", "not_disclosed") and self.value not in (None, ""):
            raise ValueError(f"status '{self.status}' must have value null (never guess)")
        return self


class GroupExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[ExtractedItem]

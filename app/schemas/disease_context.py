"""Pydantic v2 schemas for POST /api/v1/disease/context-text.

The phone has already done everything except the wording: weather (Open-Meteo,
cached on the phone), the rule verdicts, the spray advice and template texts in
English + Urdu. The backend only asks the LLM to rewrite those texts more
naturally, then checks the reply. See .dev/modules/disease/context-layer-design.md.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Texts(BaseModel):
    """One language's card text. A field is null when the card has no such line."""

    weather_summary: str = Field(max_length=600)
    fit_text: Optional[str] = Field(default=None, max_length=600)
    risk_text: Optional[str] = Field(default=None, max_length=600)
    spray_text: Optional[str] = Field(default=None, max_length=600)


class BiName(BaseModel):
    en: str
    ur: str


class TopClass(BaseModel):
    label_key: str
    p: float = Field(ge=0, le=1)


class VerdictIn(BaseModel):
    fit: Literal["supports", "neutral", "against", "no_link"]
    why: dict[str, Optional[str]] = {}


class OtherVerdict(BaseModel):
    label_key: str
    fit: Literal["supports", "neutral", "against", "no_link"]


class RiskItem(BaseModel):
    label_key: str
    name: BiName


class SprayIn(BaseModel):
    status: Literal["now", "later", "no_window", "unknown"]
    best_hour: Optional[str] = None  # local wall clock "YYYY-MM-DDTHH:MM"
    blocker: Optional[Literal["rain", "wind", "heat"]] = None
    hours_to_rain: Optional[int] = None


class ContextTextRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    crop: str = Field(max_length=32)
    label_key: Optional[str] = Field(default=None, max_length=64)
    display_label: str = Field(max_length=200)
    confidence: float = Field(ge=0, le=1)
    top3: list[TopClass] = Field(default_factory=list, max_length=3)
    is_unsure: bool
    is_healthy: bool
    diagnosis_name: Optional[BiName] = None
    verdict: Optional[VerdictIn] = None
    other_verdicts: list[OtherVerdict] = Field(default_factory=list, max_length=3)
    risk_watch: list[RiskItem] = Field(default_factory=list, max_length=20)
    spray: Optional[SprayIn] = None
    weather: dict[str, float] = Field(default_factory=dict)
    weather_age_hours: float = 0
    templates: dict[Literal["en", "ur"], Texts]
    forbidden_names: dict[Literal["en", "ur"], list[str]] = Field(default_factory=dict)
    rules_version: str = ""

    @field_validator("templates")
    @classmethod
    def _both_languages(cls, v: dict[str, Texts]) -> dict[str, Texts]:
        if set(v) != {"en", "ur"}:
            raise ValueError("templates must contain both 'en' and 'ur'")
        return v


class ContextTextResponse(BaseModel):
    en: Texts
    ur: Texts
    source: Literal["llm", "template"]
    model: Optional[str] = None

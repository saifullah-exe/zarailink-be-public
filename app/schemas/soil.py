"""Module 2 soil analysis: lab-value input and analysis output (SDS FR2.3/FR2.5).
Ported from Module 2 ML Model/three_pipelines/common/schemas.py (research repo)."""
from __future__ import annotations
import uuid
from datetime import date, timedelta
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator

Colour = Literal["red", "amber", "green", "grey"]
Provenance = Literal["lab_measured", "photo_estimate", "map_estimate"]


class LabValues(BaseModel):
    """The numbers on a lab report. SDS FR2.5: pH 0-14, numbers non-negative; anything else is a 422."""
    ph: Optional[float] = Field(None, ge=0, le=14)
    ph_method: Literal["paste", "1:2.5", "1:1", "unknown"] = "unknown"
    ec: Optional[float] = Field(None, ge=0)
    ec_unit: Literal["dS/m", "mS/cm", "mmhos/cm", "uS/cm"] = "dS/m"
    om_pct: Optional[float] = Field(None, ge=0)
    oc_pct: Optional[float] = Field(None, ge=0)
    n_total_pct: Optional[float] = Field(None, ge=0)
    p_mgkg: Optional[float] = Field(None, ge=0)
    p_method: Literal["olsen", "ab_dtpa", "bray", "unknown"] = "unknown"
    k_mgkg: Optional[float] = Field(None, ge=0)
    k_method: Literal["nh4oac", "ab_dtpa", "unknown"] = "unknown"
    zn_mgkg: Optional[float] = Field(None, ge=0)
    fe_mgkg: Optional[float] = Field(None, ge=0)
    mn_mgkg: Optional[float] = Field(None, ge=0)
    cu_mgkg: Optional[float] = Field(None, ge=0)
    b_mgkg: Optional[float] = Field(None, ge=0)
    sat_pct: Optional[float] = Field(None, ge=0)
    sar: Optional[float] = Field(None, ge=0)
    esp: Optional[float] = Field(None, ge=0, le=100)
    cec: Optional[float] = Field(None, ge=0)
    gypsum_req_t_acre: Optional[float] = Field(None, ge=0)
    ec_iw: Optional[float] = Field(None, ge=0)       # irrigation water, uS/cm
    sar_iw: Optional[float] = Field(None, ge=0)
    rsc: Optional[float] = None                       # can be negative

    @field_validator("*", mode="before")
    @classmethod
    def _no_blank(cls, v):
        return None if v == "" else v


class CropContext(BaseModel):
    crop: Optional[Literal["wheat", "rice", "cotton", "maize", "sugarcane"]] = None
    variety: Optional[Literal["basmati", "coarse", "hybrid", "opv", "spring", "ratoon"]] = None
    irrigated: bool = True
    rainfall_mm: Optional[float] = Field(None, ge=0)
    province: Optional[Literal["punjab", "sindh", "kp", "balochistan", "gb", "ajk", "ict"]] = None
    district: Optional[str] = Field(None, max_length=60)


class LabInput(LabValues, CropContext):
    """What the engine reads: the report values + the crop context."""


# ---- API bodies (.dev/api/15-soil-and-plots.md §19.2) ----
class AdviceIn(CropContext):
    values: LabValues
    farm_plot_id: Optional[uuid.UUID] = None
    lang: Optional[str] = Field(None, max_length=5)


class AnalysisIn(AdviceIn):
    farm_plot_id: uuid.UUID
    input_type: Literal["scan", "manual"]
    sample_date: Optional[date] = None
    lab_name: Optional[str] = Field(None, max_length=200)

    @field_validator("sample_date")
    @classmethod
    def _sane_date(cls, v):
        if v is not None and not date(2000, 1, 1) <= v <= date.today() + timedelta(days=1):
            raise ValueError("sample_date must be a real report date (2000 to today)")
        return v


class ParseLine(BaseModel):
    text: str = Field(max_length=500)
    confidence: Optional[float] = Field(None, ge=0, le=1)
    box: Optional[list[float]] = Field(None, min_length=4, max_length=4)    # [left, top, right, bottom] px


class ParseIn(BaseModel):
    lines: list[ParseLine] = Field(min_length=1, max_length=400)
    page_width: Optional[int] = Field(None, ge=1)
    page_height: Optional[int] = Field(None, ge=1)
    lang: Optional[str] = Field(None, max_length=5)


class Result(BaseModel):
    name: str
    value: Optional[float] = None
    unit: str = ""
    band: Optional[str] = None
    status: Optional[Literal["Low", "Medium", "Optimal", "High"]] = None
    colour: Colour = "grey"
    confidence: float = 1.0
    provenance: Provenance = "lab_measured"
    source_ids: list[str] = []
    rule_ids: list[str] = []
    method_notes: str = ""
    label: Optional[str] = None               # filled by soil_text.localize (farmer language)
    status_text: Optional[str] = None


class Product(BaseModel):
    name: str
    bags_per_acre: Optional[float] = None     # 50 kg bags
    kg_per_acre: Optional[float] = None
    timing: str = ""


class Advice(BaseModel):
    layer: Literal["soil", "crop"]
    text_en: str
    text_ur: Optional[str] = None             # kept for the research-repo contract; use `text` (any language)
    products: list[Product] = []
    rule_ids: list[str] = []
    extras: dict = {}
    msg: Optional[dict] = None                # {"key", "params"} -> soil_text renders any language
    text: Optional[str] = None                # filled by soil_text.localize


class Output(BaseModel):
    pipeline: Literal["P1", "P2", "P3"] = "P3"
    version: str = "p3-0.1"
    inputs_echo: dict = {}
    results: list[Result] = []
    advice: list[Advice] = []
    warnings: list[str] = []                  # English
    warning_msgs: list[dict] = []             # same warnings as {"key", "params"}
    needs_input: list[str] = []               # codes, e.g. "crop", "confirm ph"
    needs_retake: bool = False
    lang: str = "en"                          # set by soil_text.localize
    warnings_text: list[str] = []
    needs_input_text: list[str] = []

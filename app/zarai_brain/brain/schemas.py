"""Wire format, shared with the app (lib/features/zarai_bot/models/chat_models.dart)
and the backend proxy (lib/frontend/module3_crop_advisory_backend.md §5)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)
    lang: Literal["ur", "en"] = "ur"
    input_mode: Literal["text", "voice"] = "text"
    history: list[Turn] = Field(default_factory=list, max_length=40)
    focus_crop_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)

    @field_validator("message")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("empty message")
        return v


class Action(BaseModel):
    type: str
    crop: str | None = None
    crop_id: str | None = None


class Source(BaseModel):
    id: str
    title: str


class ChatReply(BaseModel):
    answer: str
    key_points: list[str] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    # llm: model answer grounded in retrieval · retrieval: quoted from the
    # knowledge base (model off / down / failed checks) · rules: canned reply
    source: Literal["llm", "retrieval", "rules"]
    lang: Literal["ur", "en"]
    confidence: Literal["high", "medium", "low"] = "medium"
    flags: list[str] = Field(default_factory=list)
    model: str | None = None
    latency_ms: int = 0
    conversation_id: str | None = None

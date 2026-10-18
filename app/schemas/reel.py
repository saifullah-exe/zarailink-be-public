import uuid
from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.reel_tags import CROP_TAGS, TOPIC_TAGS, DISEASE_TAG_RE


def _norm(tags: list[str]) -> list[str]:
    seen, out = set(), []
    for t in tags:
        t = t.strip().lower()
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def check_crops(v: list[str]) -> list[str]:
    v = _norm(v)
    if len(v) > 5:
        raise ValueError("At most 5 crop tags")
    bad = [t for t in v if t not in CROP_TAGS]
    if bad:
        raise ValueError(f"Unknown crop tags: {bad}")
    return v


def check_topics(v: list[str]) -> list[str]:
    v = _norm(v)
    if len(v) > 8:
        raise ValueError("At most 8 topic tags")
    bad = [t for t in v if t not in TOPIC_TAGS and not DISEASE_TAG_RE.match(t)]
    if bad:
        raise ValueError(f"Unknown topic tags: {bad}")
    return v


class ReelCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    public_id: str = Field(max_length=255)
    title: str = Field(min_length=3, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    crop_tags: list[str] = Field(default_factory=list)
    topic_tags: list[str] = Field(default_factory=list)

    @field_validator("crop_tags")
    @classmethod
    def _crops(cls, v):
        return check_crops(v)

    @field_validator("topic_tags")
    @classmethod
    def _topics(cls, v):
        return check_topics(v)

    @model_validator(mode="after")
    def _one_tag(self):
        if not self.crop_tags and not self.topic_tags:
            raise ValueError("At least one tag is required")
        return self


class ReelUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: Optional[str] = Field(default=None, min_length=3, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    crop_tags: Optional[list[str]] = None
    topic_tags: Optional[list[str]] = None

    @field_validator("crop_tags")
    @classmethod
    def _crops(cls, v):
        return None if v is None else check_crops(v)

    @field_validator("topic_tags")
    @classmethod
    def _topics(cls, v):
        return None if v is None else check_topics(v)


class ViewIn(BaseModel):
    watch_pct: int = Field(ge=0, le=100)


class CommentIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text_content: str = Field(min_length=1, max_length=500)
    parent_comment_id: Optional[uuid.UUID] = None


class RejectIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    reason: Optional[str] = Field(default=None, max_length=500)


# --- responses ---------------------------------------------------------------

class ContributorMini(BaseModel):
    id: uuid.UUID
    full_name: Optional[str] = None
    profile_photo_url: Optional[str] = None
    is_verified: bool = False


class ReelCard(BaseModel):
    id: uuid.UUID
    title: str
    description: Optional[str] = None
    playback_url: str  # 480p MP4, plays everywhere
    hls_url: Optional[str] = None  # adaptive HLS (.m3u8); prefer it when the player supports HLS
    thumbnail_url: Optional[str] = None
    duration_sec: Optional[int] = None
    crop_tags: list[str]
    topic_tags: list[str]
    like_count: int
    save_count: int
    share_count: int
    comment_count: int
    view_count: int
    created_at: datetime
    contributor: ContributorMini
    liked_by_me: bool = False
    saved_by_me: bool = False


class ReelOwnerView(ReelCard):
    status: str
    rejection_reason: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    video_url: str


class CommentOut(BaseModel):
    id: uuid.UUID
    reel_id: uuid.UUID
    parent_comment_id: Optional[uuid.UUID] = None
    text_content: str
    created_at: datetime
    author: ContributorMini
    reply_count: int = 0
    like_count: int = 0
    liked_by_me: bool = False


class UploadSignature(BaseModel):
    upload_url: str
    fields: dict[str, Any]
    max_bytes: int
    max_duration_sec: int


class ReelAnalytics(BaseModel):
    reel_id: uuid.UUID
    unique_viewers: int
    total_plays: int
    avg_watch_pct: float
    completion_rate: float
    like_count: int
    save_count: int
    share_count: int
    comment_count: int


class ContributorProfile(ContributorMini):
    bio: Optional[str] = None
    reel_count: int
    total_likes: int
    follower_count: int
    is_following: bool


class PlatformAnalytics(BaseModel):
    reels_by_status: dict[str, int]
    totals: dict[str, int]
    avg_watch_pct: float
    top_reels: list[dict]
    top_contributors: list[dict]
    flagged_contributors: list[dict]

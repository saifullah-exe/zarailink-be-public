import uuid
from typing import Optional
from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_admin, get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import CursorPage
from app.schemas.reel import (
    CommentIn, CommentOut, ContributorProfile, PlatformAnalytics, ReelAnalytics, ReelCard, ReelCreate,
    ReelOwnerView, ReelUpdate, RejectIn, UploadSignature, ViewIn,
)
from app.services import reel_service as svc

router = APIRouter()

# Route order matters: every route whose first segment is a literal MUST be declared before
# any /{reel_id}... route, or the path parameter captures it (e.g. "moderation" is not a UUID -> 422).


# --- literal routes ----------------------------------------------------------

@router.get("/tags")
async def tags(response: Response, _: User = Depends(get_current_user)):
    response.headers["Cache-Control"] = "public, max-age=86400"
    return svc.tag_vocabulary()


@router.get("/feed", response_model=CursorPage[ReelCard])
async def feed(cursor: Optional[str] = None, limit: int = Query(10, ge=1, le=30),
               user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.for_you_feed(db, user, cursor, limit)


@router.get("/following", response_model=CursorPage[ReelCard])
async def following(cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
                    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.following_feed(db, user, cursor, limit)


@router.get("/trending")
async def trending(limit: int = Query(20, ge=1, le=50),
                   user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await svc.trending(db, user, limit)}


@router.get("/saved", response_model=CursorPage[ReelCard])
async def saved(cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
                user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.saved_reels(db, user, cursor, limit)


@router.get("/recent", response_model=CursorPage[ReelCard])
async def recent(cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
                 user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.recently_watched(db, user, cursor, limit)


@router.get("/mine", response_model=CursorPage[ReelOwnerView])
async def mine(status_: Optional[str] = Query(None, alias="status", pattern="^(pending_review|active|rejected)$"),
               cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
               user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.my_reels(db, user, status_, cursor, limit)


@router.post("/upload-signature", response_model=UploadSignature)
async def upload_signature(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.upload_signature(db, user)


@router.get("/", response_model=CursorPage[ReelCard])
async def browse(crop: Optional[str] = None, topic: Optional[str] = None,
                 q: Optional[str] = Query(None, min_length=2, max_length=50),
                 contributor_id: Optional[uuid.UUID] = None, cursor: Optional[str] = None,
                 limit: int = Query(20, ge=1, le=50),
                 user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.list_reels(db, user, crop, topic, q, contributor_id, cursor, limit)


@router.post("/", response_model=ReelOwnerView, status_code=status.HTTP_201_CREATED)
async def create_reel(data: ReelCreate, user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    return await svc.create_reel(db, user, data)


# --- moderation (admin) ------------------------------------------------------

@router.get("/moderation/queue", response_model=CursorPage[ReelOwnerView])
async def moderation_queue(cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
                           admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await svc.moderation_queue(db, admin, cursor, limit)


@router.get("/moderation/analytics", response_model=PlatformAnalytics)
async def platform_analytics(_: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await svc.platform_analytics(db)


@router.post("/moderation/cleanup-orphans")
async def cleanup_orphans(_: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await svc.cleanup_orphans(db)


@router.post("/moderation/{reel_id}/approve", response_model=ReelOwnerView)
async def approve(reel_id: uuid.UUID, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await svc.approve(db, admin, reel_id)


@router.post("/moderation/{reel_id}/reject", response_model=ReelOwnerView)
async def reject(reel_id: uuid.UUID, data: RejectIn = RejectIn(), admin: User = Depends(get_current_admin),
                 db: AsyncSession = Depends(get_db)):
    return await svc.reject(db, admin, reel_id, data.reason)


# --- contributors ------------------------------------------------------------

@router.get("/contributors/{user_id}", response_model=ContributorProfile)
async def contributor_profile(user_id: uuid.UUID, user: User = Depends(get_current_user),
                              db: AsyncSession = Depends(get_db)):
    return await svc.contributor_profile(db, user, user_id)


@router.get("/contributors/{user_id}/reels", response_model=CursorPage[ReelCard])
async def contributor_reels(user_id: uuid.UUID, cursor: Optional[str] = None, limit: int = Query(20, ge=1, le=50),
                            user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.list_reels(db, user, None, None, None, user_id, cursor, limit)


@router.put("/contributors/{user_id}/follow")
async def follow(user_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.follow(db, user, user_id, True)


@router.delete("/contributors/{user_id}/follow")
async def unfollow(user_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.follow(db, user, user_id, False)


# --- /{reel_id} routes (must stay last) --------------------------------------

@router.get("/{reel_id}", response_model=ReelOwnerView | ReelCard)
async def get_reel(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.get_reel(db, user, reel_id)


@router.patch("/{reel_id}", response_model=ReelOwnerView)
async def update_reel(reel_id: uuid.UUID, data: ReelUpdate, user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    return await svc.update_reel(db, user, reel_id, data)


@router.delete("/{reel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_reel(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await svc.delete_reel(db, user, reel_id)


@router.get("/{reel_id}/related")
async def related(reel_id: uuid.UUID, limit: int = Query(10, ge=1, le=20),
                  user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"items": await svc.related(db, user, reel_id, limit)}


@router.get("/{reel_id}/analytics", response_model=ReelAnalytics)
async def reel_analytics(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.reel_analytics(db, user, reel_id)


@router.put("/{reel_id}/like")
async def like(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.like(db, user, reel_id, True)


@router.delete("/{reel_id}/like")
async def unlike(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.like(db, user, reel_id, False)


@router.put("/{reel_id}/save")
async def save(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.save(db, user, reel_id, True)


@router.delete("/{reel_id}/save")
async def unsave(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.save(db, user, reel_id, False)


@router.post("/{reel_id}/share")
async def share(reel_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.share(db, user, reel_id)


@router.post("/{reel_id}/view", status_code=status.HTTP_204_NO_CONTENT)
async def view(reel_id: uuid.UUID, data: ViewIn, user: User = Depends(get_current_user),
               db: AsyncSession = Depends(get_db)):
    await svc.record_view(db, user, reel_id, data.watch_pct)


@router.get("/{reel_id}/comments", response_model=CursorPage[CommentOut])
async def list_comments(reel_id: uuid.UUID, parent_id: Optional[uuid.UUID] = None, cursor: Optional[str] = None,
                        limit: int = Query(20, ge=1, le=50),
                        user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await svc.list_comments(db, user, reel_id, parent_id, cursor, limit)


@router.post("/{reel_id}/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
async def create_comment(reel_id: uuid.UUID, data: CommentIn, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    return await svc.create_comment(db, user, reel_id, data)


@router.put("/{reel_id}/comments/{comment_id}/like")
async def like_comment(reel_id: uuid.UUID, comment_id: uuid.UUID, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    return await svc.like_comment(db, user, reel_id, comment_id, True)


@router.delete("/{reel_id}/comments/{comment_id}/like")
async def unlike_comment(reel_id: uuid.UUID, comment_id: uuid.UUID, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    return await svc.like_comment(db, user, reel_id, comment_id, False)


@router.delete("/{reel_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(reel_id: uuid.UUID, comment_id: uuid.UUID, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)):
    await svc.delete_comment(db, user, reel_id, comment_id)

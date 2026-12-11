# In-app notifications: producers call notify() inside their own transaction, so a
# notification exists exactly when the event it describes was committed.
import uuid
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, literal, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import Notification
from app.models.user import User
from app.schemas.common import CursorPage
from app.schemas.notification import NotificationOut
from app.services import notice_text
from app.services.reel_ranking import decode_cursor, encode_cursor


def notify(db: AsyncSession, user_id, type_: str, title: str, body: str, data: Optional[dict] = None,
           push: Optional[dict] = None) -> None:
    """Queue a notification on the caller's session; it commits (or rolls back) with the event.
    The matching FCM push is queued too and sent by get_db only after that commit succeeds. `push` =
    {title_en, title_ur, body_en, body_ur}: the push shows English then Urdu and carries the four texts in `data`;
    the in-app row keeps `title` / `body` (the reader's language)."""
    data_str = {k: str(v) for k, v in (data or {}).items()}
    db.add(Notification(user_id=user_id, type=type_, title=title, body=body, data_json=data_str))
    ptitle, pbody = notice_text.bilingual(**push) if push else (title, body)
    db.info.setdefault("pending_push", []).append((user_id, ptitle, pbody, {**data_str, **(push or {}), "type": type_}))


async def notify_t(db: AsyncSession, user_id, type_: str, key: str, data: Optional[dict] = None, **kw) -> None:
    """notify() with the title/body of notice_text `key` in the reader's preferred_language (in-app list); the push
    is English + Urdu. The push data carries `lang` so the app reads it aloud in the right voice."""
    lang = notice_text.lang_of(await db.get(User, user_id))
    notify(db, user_id, type_, notice_text.t(key + "_title", lang, **kw), notice_text.t(key + "_body", lang, **kw),
           {**(data or {}), "lang": lang}, push=notice_text.en_ur(notice_text.t, key, **kw))


def _out(n: Notification) -> NotificationOut:
    return NotificationOut(id=n.id, type=n.type, title=n.title, body=n.body, data=n.data_json,
                           is_read=n.is_read, created_at=n.created_at)


async def list_for_user(db: AsyncSession, user: User, unread_only: bool, cursor: Optional[str],
                        limit: int) -> CursorPage[NotificationOut]:
    # ponytail: no (user_id, created_at) index yet; add one in a migration once the table grows
    q = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    if cursor:
        ts, id_ = decode_cursor(cursor)
        q = q.where(tuple_(Notification.created_at, Notification.id) <
                    tuple_(literal(ts, Notification.created_at.type), literal(id_, Notification.id.type)))
    rows = (await db.execute(q.order_by(Notification.created_at.desc(), Notification.id.desc())
                             .limit(limit + 1))).scalars().all()
    more = len(rows) > limit
    rows = rows[:limit]
    nxt = encode_cursor(rows[-1].created_at, rows[-1].id) if more and rows else None
    return CursorPage(items=[_out(n) for n in rows], next_cursor=nxt)


async def unread_count(db: AsyncSession, user: User) -> int:
    return (await db.execute(select(func.count()).where(
        Notification.user_id == user.id, Notification.is_read.is_(False)))).scalar()


async def mark_read(db: AsyncSession, user: User, notification_id: uuid.UUID) -> NotificationOut:
    n = (await db.execute(select(Notification).where(
        Notification.id == notification_id, Notification.user_id == user.id))).scalars().first()
    if not n:  # someone else's notification is indistinguishable from a missing one
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    return _out(n)


async def mark_all_read(db: AsyncSession, user: User) -> int:
    res = await db.execute(update(Notification).where(
        Notification.user_id == user.id, Notification.is_read.is_(False)).values(is_read=True))
    return res.rowcount

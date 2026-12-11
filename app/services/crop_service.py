# Module 3 sync: crops, field actions, server alerts, FR3.5 dismissal log. The phone makes every id,
# so writes are upserts by id. Another farmer's crop/alert is a 404; another farmer's id on an upsert is a 409.
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, case, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.models.crop import Crop
from app.models.crop_action import CropAction
from app.models.crop_alert import CropAlert, NotificationLog
from app.models.farm_plot import FarmPlot
from app.models.user import User
from app.schemas.crop import AlertLogIn, AlertOut, CropIn, CropOut, naive_utc
from app.schemas.crop_action import CropActionIn, CropActionOut
from app.services import advisory_logic as L


def _now() -> datetime:
    """Naive UTC, like every other timestamp column here. (Assigning func.now() to an ORM attribute leaves a SQL
    expression on the object that blows up on the next read in the same session.)"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _crop_out(c: Crop, plot_name) -> CropOut:
    return CropOut(id=c.id, farm_plot_id=c.farm_plot_id, plot_name=plot_name, crop_type=c.crop_type,
                   variety=c.variety, sowing_date=c.sowing_date, expected_harvest_date=c.expected_harvest_date,
                   actual_harvest_date=c.actual_harvest_date, growth_stage=c.growth_stage,
                   health_status=c.health_status, status=c.status, area_acres=c.area_acres, notes=c.notes,
                   created_at=c.created_at, updated_at=c.updated_at)


async def list_crops(db: AsyncSession, user: User) -> list[CropOut]:
    rows = await db.execute(
        select(Crop, FarmPlot.plot_name).outerjoin(FarmPlot, FarmPlot.id == Crop.farm_plot_id)
        .where(Crop.farmer_id == user.id, Crop.deleted_at.is_(None)).order_by(Crop.created_at.desc()))
    return [_crop_out(c, name) for c, name in rows]


def _check_sowing(d: date) -> None:
    """Only on create or when the date is edited: an old sugarcane/harvested crop must keep syncing other edits."""
    today = date.today()
    if not today - timedelta(days=400) <= d <= today + timedelta(days=180):
        raise HTTPException(422, "sowing_date must be within 400 days back and 180 days ahead")


async def upsert_crop(db: AsyncSession, user: User, body: CropIn) -> tuple[CropOut, bool]:
    """-> (stored crop, created). 409 = id belongs to another farmer, 410 = soft-deleted (phone drops it)."""
    row = await db.get(Crop, body.id)
    if row and row.farmer_id != user.id:
        raise HTTPException(409, "Crop id belongs to another user")
    if row and row.deleted_at:
        raise HTTPException(410, "Crop was deleted")
    created = row is None
    if created or row.sowing_date != body.sowing_date:
        _check_sowing(body.sowing_date)
    plot_name = None
    if body.farm_plot_id:
        plot_name = (await db.execute(select(FarmPlot.plot_name).where(
            FarmPlot.id == body.farm_plot_id, FarmPlot.farmer_id == user.id))).scalar_one_or_none()
        if plot_name is None:
            raise HTTPException(422, "farm_plot_id is not one of your plots")
        if body.status == "active":
            # one sown crop per plot (Saif, 2026-12-03): harvest / fail / delete the old one first
            other = (await db.execute(select(Crop.id).where(
                Crop.farm_plot_id == body.farm_plot_id, Crop.status == "active", Crop.deleted_at.is_(None),
                Crop.id != body.id).limit(1))).first()
            if other:
                raise HTTPException(409, "plot_has_active_crop")
    values = body.model_dump(exclude={"id"})
    if created:
        # ponytail: two simultaneous first syncs of one id -> IntegrityError 500; the phone's retry then updates
        row = Crop(id=body.id, farmer_id=user.id, **values)
        db.add(row)
    else:
        for k, v in values.items():
            setattr(row, k, v)
    try:
        await db.flush()
    except IntegrityError as e:     # a second active crop on the plot synced at the same moment
        if "uq_crops_one_active_per_plot" in str(e.orig):
            raise HTTPException(409, "plot_has_active_crop")
        raise
    await db.refresh(row)
    return _crop_out(row, plot_name), created


async def _owned_crop(db: AsyncSession, user: User, crop_id: uuid.UUID) -> Crop:
    crop = await db.get(Crop, crop_id)
    if not crop or crop.farmer_id != user.id:
        raise HTTPException(404, "Crop not found")
    return crop


async def delete_crop(db: AsyncSession, user: User, crop_id: uuid.UUID) -> None:
    """Soft delete + drop its open alerts. Deleting an already-deleted crop is a no-op."""
    crop = await _owned_crop(db, user, crop_id)
    if crop.deleted_at:
        return
    crop.deleted_at = _now()
    await db.execute(delete(CropAlert).where(CropAlert.crop_id == crop.id, CropAlert.dismissed_at.is_(None)))


def _action_out(a: CropAction) -> CropActionOut:
    return CropActionOut(id=a.id, crop_id=a.crop_id, action_type=a.action_type, step_id=a.step_id,
                         scheduled_for=a.scheduled_for, completed_at=a.completed_at, notes=a.notes,
                         disease=a.disease, outcome=a.outcome, quantity=a.quantity, unit=a.unit,
                         created_at=a.created_at)


async def upsert_action(db: AsyncSession, user: User, crop_id: uuid.UUID, body: CropActionIn) -> CropActionOut:
    crop = await _owned_crop(db, user, crop_id)
    if crop.deleted_at:
        raise HTTPException(410, "Crop was deleted")
    if body.crop_id and body.crop_id != crop_id:
        raise HTTPException(422, "crop_id in the body doesn't match the URL")
    act = await db.get(CropAction, body.id)
    if act and (act.farmer_id != user.id or act.crop_id != crop.id):
        raise HTTPException(409, "Action id belongs to another crop or user")
    values = body.model_dump(exclude={"id", "crop_id"})
    values["completed_at"] = naive_utc(body.completed_at)
    if act:
        for k, v in values.items():
            setattr(act, k, v)
    else:
        act = CropAction(id=body.id, crop_id=crop.id, farmer_id=user.id, **values)
        db.add(act)
    crop.updated_at = _now()
    if kind := L.reminder_kind_of_action(body.action_type, body.step_id, body.notes):
        # the step is done (or the farmer moved it): every reminder of it (due, _soon, _postponed, _late<n>, _merged,
        # _closed, and the _m<date> ones of earlier moves) leaves the active list and is never pushed (contract §4).
        # Matched by the id prefix <kind>_<step>_<crop key>, which no other step shares (the crop key follows the
        # step id). A move keeps the ids of its own new date. Expired, not deleted: a deleted row would also drop
        # out of today's push count and let a 4th push through (found on the live DB 2026-11-28); the id also stops
        # the job re-making it.
        moved = L.is_move({"type": body.action_type, "notes": body.notes}) and body.scheduled_for
        keep = f"_m{L.ymd(body.scheduled_for)}" if moved else None
        await db.execute(update(CropAlert).where(
            CropAlert.farmer_id == user.id, CropAlert.dismissed_at.is_(None),
            CropAlert.id.startswith(L.task_id(kind, body.step_id, str(crop.id)), autoescape=True),
            *([~CropAlert.id.contains(keep, autoescape=True)] if keep else []),
            or_(CropAlert.valid_until.is_(None), CropAlert.valid_until > func.now()))
            .values(valid_until=_now()))
    await db.flush()
    await db.refresh(act)
    return _action_out(act)


async def delete_action(db: AsyncSession, user: User, crop_id: uuid.UUID, action_id: uuid.UUID) -> None:
    """Undo. 204 also when the action is already gone."""
    crop = await _owned_crop(db, user, crop_id)
    await db.execute(delete(CropAction).where(CropAction.id == action_id, CropAction.crop_id == crop.id))


def _alert_out(a: CropAlert) -> AlertOut:
    return AlertOut(id=a.id, crop_id=a.crop_id, alert_type=a.alert_type, severity=a.severity, title=a.title,
                    message=a.message, action=a.action, created_at=a.created_at, valid_until=a.valid_until)


async def list_alerts(db: AsyncSession, user: User, active: bool, crop_id: uuid.UUID | None) -> list[AlertOut]:
    """Red first, then newest. active = not dismissed and not expired."""
    q = select(CropAlert).where(CropAlert.farmer_id == user.id)
    if active:
        q = q.where(CropAlert.dismissed_at.is_(None),
                    or_(CropAlert.valid_until.is_(None), CropAlert.valid_until > func.now()))
    if crop_id:
        q = q.where(CropAlert.crop_id == crop_id)
    rank = case((CropAlert.severity == "red", 0), (CropAlert.severity == "amber", 1), else_=2)
    rows = await db.execute(q.order_by(rank, CropAlert.created_at.desc()).limit(200))
    return [_alert_out(a) for a in rows.scalars()]


async def dismiss_alert(db: AsyncSession, user: User, alert_id: str) -> None:
    a = await db.get(CropAlert, (user.id, alert_id))
    if not a:
        raise HTTPException(404, "Alert not found")
    if a.dismissed_at:
        return  # idempotent
    a.dismissed_at = _now()
    db.add(NotificationLog(farmer_id=user.id, alert_id=a.id, crop_id=a.crop_id, alert_type=a.alert_type,
                           severity=a.severity, title=a.title, dismissed_at=_now(), source="server"))


async def log_dismissal(db: AsyncSession, user: User, body: AlertLogIn) -> None:
    """Phone-made alert dismissed: log it once, and dismiss a server alert with the same id (ids match by design)."""
    seen = (await db.execute(select(NotificationLog.id).where(
        NotificationLog.farmer_id == user.id, NotificationLog.alert_id == body.alert_id).limit(1))).first()
    if not seen:
        db.add(NotificationLog(farmer_id=user.id, alert_id=body.alert_id, crop_id=body.crop_id,
                               alert_type=body.alert_type, severity=body.severity, title=body.title,
                               dismissed_at=naive_utc(body.dismissed_at), source="app"))
    await db.execute(update(CropAlert).where(and_(
        CropAlert.farmer_id == user.id, CropAlert.id == body.alert_id, CropAlert.dismissed_at.is_(None)))
        .values(dismissed_at=_now()))

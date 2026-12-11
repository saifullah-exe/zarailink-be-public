import asyncio
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models.feedback import Feedback
from app.models.user import User
from app.schemas.feedback import FeedbackCreate
from app.services import feedback_service as svc


class FakeDB:
    """Just enough AsyncSession for feedback_service: a count query, add/flush/refresh and get()."""

    def __init__(self, sent_today=0, objs=None):
        self.sent_today, self.objs, self.added, self.info = sent_today, objs or {}, [], {}

    async def execute(self, _q):
        return SimpleNamespace(scalar=lambda: self.sent_today)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def refresh(self, obj):
        obj.status = obj.status or "open"

    async def get(self, model, id_):
        return self.objs.get((model, id_))


USER = SimpleNamespace(id=uuid.uuid4())
DATA = FeedbackCreate(category="bug", title="Crash on save", description="It closes when I save a crop")


def test_schema_trims_and_rejects_bad_input():
    d = FeedbackCreate(category="support", title="  Call me please  ", description="   ")
    assert d.title == "Call me please" and d.description is None  # blank description stored as NULL
    for bad in ({"category": "spam", "title": "Hello"}, {"category": "bug", "title": "  ab  "},
                {"category": "bug", "title": "x" * 256}, {"category": "bug", "title": "ok ok", "description": "d" * 5001}):
        with pytest.raises(ValidationError):
            FeedbackCreate(**bad)


def test_daily_limit_returns_429():
    with pytest.raises(HTTPException) as e:
        asyncio.run(svc.create(FakeDB(sent_today=svc.DAILY_LIMIT), USER, DATA, None))
    assert e.value.status_code == 429


def test_non_image_screenshot_is_rejected_before_upload(monkeypatch):
    async def must_not_upload(*_):
        raise AssertionError("uploaded a non-image")
    monkeypatch.setattr(svc.storage_service, "upload_image", must_not_upload)
    pdf = SimpleNamespace(filename="report.pdf", content_type="application/pdf", size=100)
    with pytest.raises(HTTPException) as e:
        asyncio.run(svc.create(FakeDB(), USER, DATA, pdf))
    assert e.value.status_code == 422
    big = SimpleNamespace(filename="big.png", content_type="image/png", size=svc.MAX_SCREENSHOT_BYTES + 1)
    with pytest.raises(HTTPException) as e:
        asyncio.run(svc.create(FakeDB(), USER, DATA, big))
    assert e.value.status_code == 413


def test_create_stores_screenshot_url(monkeypatch):
    async def fake_upload(_file, folder):
        assert folder == svc.SCREENSHOT_FOLDER
        return "https://res.cloudinary.com/x/image/upload/shot.png"
    monkeypatch.setattr(svc.storage_service, "upload_image", fake_upload)
    db = FakeDB(sent_today=svc.DAILY_LIMIT - 1)  # the 10th message of the day is still allowed
    png = SimpleNamespace(filename="shot.png", content_type="image/png", size=1000)
    fb = asyncio.run(svc.create(db, USER, DATA, png))
    assert db.added == [fb] and fb.user_id == USER.id and fb.category == "bug"
    assert fb.screenshot_url.endswith("shot.png") and fb.status == "open"


def test_resolving_notifies_the_user_once():
    fid, uid = uuid.uuid4(), uuid.uuid4()
    fb = Feedback(id=fid, user_id=uid, category="bug", title="Crash on save", status="open",
                  created_at=datetime(2026, 11, 28, 9, 0))
    user = User(id=uid, full_name="Ali", phone_number="+923001234567")
    db = FakeDB(objs={(Feedback, fid): fb, (User, uid): user})
    out = asyncio.run(svc.admin_set_status(db, fid, "resolved"))
    assert out.status == "resolved" and out.user_phone == "+923001234567"
    (n,) = db.added
    assert n.user_id == uid and n.type == "feedback_resolved" and n.data_json == {"feedback_id": str(fid), "lang": "ur"}
    asyncio.run(svc.admin_set_status(db, fid, "resolved"))  # no change -> no second notification
    assert len(db.added) == 1
    with pytest.raises(HTTPException) as e:
        asyncio.run(svc.admin_set_status(db, uuid.uuid4(), "resolved"))
    assert e.value.status_code == 404


def test_http_layer_form_validation_and_admin_guard(monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.auth import get_current_user
    from app.core.database import get_db
    from app.main import app

    farmer = User(id=uuid.uuid4(), roles=["farmer"])

    async def fake_db():
        yield FakeDB()

    async def fake_create(_db, user, data, shot):
        return Feedback(id=uuid.uuid4(), user_id=user.id, category=data.category, title=data.title,
                        description=data.description, status="open", created_at=datetime(2026, 11, 28))
    monkeypatch.setattr(svc, "create", fake_create)
    app.dependency_overrides.update({get_current_user: lambda: farmer, get_db: fake_db})
    try:
        c = TestClient(app)
        ok = c.post("/api/v1/feedback", data={"category": "feature", "title": "Dark mode please"})
        assert ok.status_code == 201 and ok.json()["category"] == "feature"
        bad = c.post("/api/v1/feedback", data={"category": "spam", "title": "x"})
        assert bad.status_code == 422 and {e["loc"][0] for e in bad.json()["detail"]} == {"category", "title"}
        assert c.get("/api/v1/admin/feedback").status_code == 403  # farmer is not an admin
    finally:
        app.dependency_overrides.clear()

import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from app.models.deal import Deal
from app.models.deal_dispute import DealDispute
from app.models.notification import Notification
from app.models.user import User
from app.schemas.deal import DealStatusUpdateRequest
from app.schemas.dispute import DisputeCreate
from app.services import deal_service, dispute_service as svc, reliability


class FakeDB:
    """get() from a dict; execute() returns queued counts first, then the 'existing dispute' lookup."""

    def __init__(self, objs=None, existing=None, counts=()):
        self.objs, self.existing, self.counts, self.added, self.info = objs or {}, existing, list(counts), [], {}

    async def get(self, model, id_):
        return self.objs.get((model, id_))

    async def execute(self, _q):
        if self.counts:
            v = self.counts.pop(0)
            return NS(scalar=lambda: v)
        return NS(scalars=lambda: NS(first=lambda: self.existing))

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def refresh(self, obj):
        if isinstance(obj, DealDispute):  # server defaults
            obj.id = obj.id or uuid.uuid4()
            obj.status = obj.status or "open"
            obj.created_at = obj.created_at or datetime(2026, 11, 28)

    async def commit(self):
        pass


FARMER, BUYER, OUTSIDER = (User(id=uuid.uuid4(), full_name=n, reliability_score=5.0) for n in ("F", "B", "X"))


def make_deal(status="picked_up", age_days=3):
    d = Deal(id=uuid.uuid4(), farmer_id=FARMER.id, buyer_id=BUYER.id, status=status, agreed_price=3000,
             agreed_quantity=10, confirmed_at=svc._utcnow() - timedelta(days=age_days))
    return d, FakeDB(objs={(Deal, d.id): d, (User, FARMER.id): FARMER, (User, BUYER.id): BUYER})


@pytest.fixture
def recalcs(monkeypatch):
    calls = []

    async def fake(_db, ids):
        calls.append(set(ids))
    monkeypatch.setattr(svc.reliability, "recalculate", fake)
    return calls


def notices(db):
    return [(n.user_id, n.type) for n in db.added if isinstance(n, Notification)]


def test_score_formula():
    assert reliability.score(0, 0) == 5.0       # new user = the column default
    assert reliability.score(0, 1) == 2.5       # one flag, no history
    assert reliability.score(10, 1) == 4.29     # a long clean record softens one flag
    assert reliability.score(10, 0) == 5.0
    assert reliability.score(3, 2) < reliability.score(3, 1) < reliability.score(3, 0)


def test_recalculate_writes_score_from_counts():
    user = User(id=uuid.uuid4(), reliability_score=5.0)
    db = FakeDB(objs={(User, user.id): user}, counts=[4, 1])  # 4 completed deals, 1 flag against
    asyncio.run(reliability.recalculate(db, [user.id, user.id]))  # duplicates counted once
    assert user.reliability_score == reliability.score(4, 1) == 3.75


def test_buyer_flags_deal(recalcs):
    deal, db = make_deal("ready_for_pickup")
    d = asyncio.run(svc.flag(db, deal.id, BUYER, DisputeCreate(reason="not_delivered", description="  never came ")))
    assert deal.status == "disputed" and d.previous_status == "ready_for_pickup"
    assert d.raised_by_id == BUYER.id and d.against_user_id == FARMER.id and d.description == "never came"
    assert notices(db) == [(FARMER.id, "deal_disputed")]
    assert recalcs == [{FARMER.id, BUYER.id}]


@pytest.mark.parametrize("who,status,age,existing,code", [
    ("outsider", "picked_up", 3, None, 403),
    ("buyer", "completed", 3, None, 409),
    ("buyer", "cancelled", 3, None, 409),
    ("buyer", "picked_up", 31, None, 422),       # outside the 30-day window
    ("farmer", "picked_up", 3, "already", 409),  # once per deal
])
def test_flag_rules(recalcs, who, status, age, existing, code):
    deal, db = make_deal(status, age)
    db.existing = DealDispute(deal_id=deal.id) if existing else None
    user = {"outsider": OUTSIDER, "buyer": BUYER, "farmer": FARMER}[who]
    with pytest.raises(HTTPException) as e:
        asyncio.run(svc.flag(db, deal.id, user, DisputeCreate(reason="other")))
    assert e.value.status_code == code and deal.status == status and not recalcs


def open_dispute(deal, db):
    d = DealDispute(id=uuid.uuid4(), deal_id=deal.id, raised_by_id=BUYER.id, against_user_id=FARMER.id,
                    reason="not_delivered", previous_status="ready_for_pickup", status="open",
                    created_at=datetime(2026, 11, 28))
    db.objs[(DealDispute, d.id)] = d
    deal.status = "disputed"
    return d


def test_dismiss_restores_the_deal(recalcs):
    deal, db = make_deal()
    d = open_dispute(deal, db)
    out = asyncio.run(svc.admin_resolve(db, d.id, "dismissed", "buyer confirmed delivery"))
    assert out.status == "dismissed" and deal.status == "ready_for_pickup" and d.resolved_at
    assert sorted(notices(db)) == sorted([(FARMER.id, "deal_dispute_resolved"), (BUYER.id, "deal_dispute_resolved")])
    assert recalcs == [{FARMER.id, BUYER.id}]
    with pytest.raises(HTTPException) as e:  # decided once
        asyncio.run(svc.admin_resolve(db, d.id, "upheld", None))
    assert e.value.status_code == 409


def test_uphold_keeps_the_deal_frozen(recalcs):
    deal, db = make_deal()
    d = open_dispute(deal, db)
    out = asyncio.run(svc.admin_resolve(db, d.id, "upheld", None))
    assert out.status == "upheld" and deal.status == "disputed" and out.against_user_name == "F"


def test_disputed_deal_cannot_move(monkeypatch):
    deal, db = make_deal("disputed")

    async def fake_get(*_):
        return deal
    monkeypatch.setattr(deal_service, "get_deal_by_id", fake_get)
    for target in ("completed", "cancelled", "ready_for_pickup"):
        with pytest.raises(ValueError, match="Invalid status transition"):
            asyncio.run(deal_service.update_deal_status(deal.id, FARMER.id, DealStatusUpdateRequest(status=target), db))


def test_completing_a_deal_recalculates_both_scores(monkeypatch):
    deal, db = make_deal("completed_by_farmer")
    calls = []

    async def fake_get(*_):
        return deal

    async def fake_recalc(_db, ids):
        calls.append(set(ids))
    monkeypatch.setattr(deal_service, "get_deal_by_id", fake_get)
    monkeypatch.setattr(deal_service.reliability, "recalculate", fake_recalc)
    asyncio.run(deal_service.update_deal_status(deal.id, BUYER.id, DealStatusUpdateRequest(status="completed"), db))
    assert deal.status == "completed" and calls == [{FARMER.id, BUYER.id}]

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.notification import Notification
from app.models.user import User
from app.services import zarai_agent as za

NOW = datetime(2026, 11, 28, 12, 0)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def mandate(**over):
    m = dict(created_at=NOW - timedelta(days=5), deadline=NOW + timedelta(days=5), reservation_price=2500.0,
             preferred_price=3000.0, min_buyer_score=3.0, auto_accept_enabled=True, split_order_allowed=True,
             escalation_threshold=None)
    m.update(over)
    return NS(**m)


def d(price, qty=20, avail=100, m=None, cat="grains", score=5.0, now=NOW, counters=0):
    return za.decide(price, qty, avail, m or mandate(), cat, score, now, counters)


def test_concession_curve():
    assert za.target_price(3000, 2500, 0, 0.5) == 3000 and za.target_price(3000, 2500, 1, 0.5) == 2500
    boulware, linear, conceder = (za.target_price(3000, 2500, 0.5, b) for b in (0.5, 1.0, 2.0))
    assert boulware > linear > conceder  # grains hold the price, perishables concede early
    assert za.target_price(3000, 2500, 7, 1.0) == 2500 and za.target_price(3000, 2500, -1, 1.0) == 3000


def test_below_floor_is_rejected_without_counter():
    r = d(2400)
    assert r.action == "reject" and r.price is None and not r.alert_farmer


def test_preferred_price_is_auto_accepted():
    r = d(3000)
    assert (r.action, r.price, r.quantity) == ("accept", 3000, 20)


def test_counter_follows_time_and_perishability():
    grains, veg = d(2600, cat="grains"), d(2600, cat="vegetables")  # halfway to the deadline
    assert grains.action == veg.action == "counter"
    assert grains.price == 2875 and veg.price == 2647  # ceil(2500 + 500*(1-0.5**2)) vs ceil(2500 + 500*(1-0.5**0.5))
    assert grains.price > veg.price


def test_low_trust_buyer_gets_no_concession_and_no_auto_accept():
    assert d(2600, score=2.0).price == 3000           # counter at preferred, even halfway
    r = d(3000, score=2.0)
    assert r.action == "escalate" and r.reason == "low_trust" and r.alert_farmer


def test_auto_accept_off_escalates():
    r = d(3000, m=mandate(auto_accept_enabled=False))
    assert r.action == "escalate" and r.reason == "auto_accept_off"


def test_split_not_allowed_counters_full_quantity():
    r = d(3000, qty=20, avail=100, m=mandate(split_order_allowed=False))
    assert (r.action, r.price, r.quantity, r.reason) == ("counter", 3000, 100, "split_not_allowed")


def test_deadline_passed_hands_back_to_farmer():
    assert d(3000, now=NOW + timedelta(days=6)).action == "pass"


def test_max_counters_escalates():
    r = d(2600, counters=za.MAX_COUNTERS)
    assert r.action == "escalate" and r.reason == "max_rounds"


def test_escalation_threshold_and_near_deadline_alert_the_farmer():
    assert d(2800, m=mandate(escalation_threshold=2750)).alert_farmer
    assert not d(2700, m=mandate(escalation_threshold=2750)).alert_farmer
    assert d(2400, now=NOW + timedelta(days=4, hours=12)).alert_farmer  # 12 h left, offers still below the floor
    assert not d(2400).alert_farmer


def test_never_below_reservation():
    for offer in range(2000, 3300, 37):
        for hours in range(0, 240, 7):
            for cat in ("grains", "vegetables", "livestock"):
                r = d(float(offer), now=NOW - timedelta(days=5) + timedelta(hours=hours), cat=cat)
                if r.action in ("accept", "counter"):
                    assert r.price >= 2500, (offer, hours, cat, r)


# ── handle_buyer_offer against a fake session ──
class FakeDB:
    def __init__(self, results, objs):
        self.results, self.objs, self.added, self.info = list(results), objs, [], {}

    async def execute(self, _q):
        v = self.results.pop(0)
        return NS(scalar=lambda: v, scalars=lambda: NS(first=lambda: v))

    async def get(self, model, id_):
        return self.objs.get((model, id_))

    def add(self, o):
        self.added.append(o)

    async def flush(self):
        for o in self.added:
            if isinstance(o, NegotiationOffer) and o.id is None:
                o.id = uuid.uuid4()

    @asynccontextmanager
    async def begin_nested(self):
        yield


def setup(price, qty=20, m=None, prior_agent_msgs=0, counters=0, monkeypatch=None):
    farmer, buyer = User(id=uuid.uuid4(), phone_number="+923001112233"), User(id=uuid.uuid4(), reliability_score=4.5)
    listing = Listing(id=uuid.uuid4(), agent_auto_negotiate=True, category="grains", quantity_available_maund=100,
                      pickup_location="Lahore Mandi", payment_methods_accepted=["jazzcash"])
    thread = NS(id=uuid.uuid4(), seller_id=farmer.id, buyer_id=buyer.id, listing_id=listing.id)
    offer = NegotiationOffer(id=uuid.uuid4(), thread_id=thread.id, proposer_id=buyer.id, offered_price_pkr=price,
                             offered_quantity_maund=qty, status="pending")
    m = m or mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5))
    db = FakeDB([m, prior_agent_msgs, counters], {(User, farmer.id): farmer, (User, buyer.id): buyer})
    return db, thread, listing, offer


def msgs(db):
    return [o for o in db.added if isinstance(o, NegotiationMessage)]


def notices(db):
    return [n.type for n in db.added if isinstance(n, Notification)]


def test_agent_counters_and_discloses_itself():
    db, thread, listing, offer = setup(2600)
    assert asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))
    assert offer.status == "superseded"
    counter = next(o for o in db.added if isinstance(o, NegotiationOffer))
    assert counter.proposer_id == thread.seller_id and counter.status == "pending" and counter.offered_price_pkr >= 2500
    assert all(m.by_agent and m.sender_id == thread.seller_id for m in msgs(db))
    assert "AI" in msgs(db)[0].text_content  # FR12.6 disclosure first
    assert [m.message_type for m in msgs(db)] == ["text", "offer", "text"]
    assert notices(db) == ["offer_received"]  # buyer told; the farmer is not woken


def test_agent_accepts_and_closes_deal(monkeypatch):
    calls = []

    async def fake_create(db, thread, offer, **kw):
        calls.append(kw)
    import app.services.negotiation_service as ns
    monkeypatch.setattr(ns, "create_deal_from_offer", fake_create)
    db, thread, listing, offer = setup(3000, prior_agent_msgs=1)
    assert asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))
    assert offer.status == "accepted"
    (kw,) = calls
    assert kw["by_agent"] and kw["payment_method"] == "jazzcash" and kw["pickup_address"] == "Lahore Mandi"
    assert kw["farmer_phone_for_coordination"] == "+923001112233"


def test_agent_rejects_low_offer_politely():
    db, thread, listing, offer = setup(2000, prior_agent_msgs=1)
    assert asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))
    assert offer.status == "rejected" and notices(db) == ["offer_rejected"]
    assert "2500" not in msgs(db)[0].text_content  # the floor is never revealed


def test_escalation_leaves_offer_pending_and_alerts_farmer():
    m = mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5),
                auto_accept_enabled=False)
    db, thread, listing, offer = setup(3000, m=m, prior_agent_msgs=1)
    assert asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))
    assert offer.status == "pending" and notices(db) == ["agent_escalation"]


def test_not_agent_mode_or_crash_leaves_it_to_the_farmer(monkeypatch):
    db, thread, listing, offer = setup(2600)
    listing.agent_auto_negotiate = False
    assert not asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))

    db, thread, listing, offer = setup(2600)

    def boom(*_a, **_k):
        raise RuntimeError("bug")
    monkeypatch.setattr(za, "decide", boom)
    db.info["pending_push"] = [("x",)]
    assert not asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))
    assert offer.status == "pending" and db.info["pending_push"] == [("x",)]

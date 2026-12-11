import asyncio
import random
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.notification import Notification
from app.models.user import User
from app.services import zarai_agent as za
from app.services.zarai_agent import Signals

NOW = datetime(2026, 11, 28, 12, 0)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def mandate(**over):
    m = dict(created_at=NOW - timedelta(days=5), deadline=NOW + timedelta(days=5), reservation_price=2500.0,
             preferred_price=3000.0, min_buyer_score=3.0, auto_accept_enabled=True, split_order_allowed=True,
             escalation_threshold=None)
    m.update(over)
    return NS(**m)


def d(price, qty=20, avail=100, m=None, cat="grains", score=5.0, now=NOW, counters=0, **sig):
    return za.decide(price, qty, avail, m or mandate(), cat, score, now, counters, Signals(**sig))


# ── the pure engine ──
def test_concession_curve():
    assert za.target_price(3000, 2500, 0, 0.5) == 3000 and za.target_price(3000, 2500, 1, 0.5) == 2500
    boulware, linear, conceder = (za.target_price(3000, 2500, 0.5, b) for b in (0.5, 1.0, 2.0))
    assert boulware > linear > conceder  # grains hold the price, perishables concede early


def test_counter_follows_time_and_perishability():
    grains, veg = d(2600, cat="grains"), d(2600, cat="vegetables")  # halfway to the deadline
    assert (grains.action, grains.price) == ("counter", 2875)        # ceil(2500 + 500*(1-0.5**2))
    assert (veg.action, veg.price) == ("counter", 2647)              # ceil(2500 + 500*(1-0.5**0.5))


def test_floor_rejects_far_below_but_counters_near_reservation():
    assert d(1900).action == "reject"                                 # < 80 % of reservation (no market data)
    near = d(2400)
    assert near.action == "counter" and near.price >= 2500           # still negotiates, never below reservation
    assert d(2050, market_price=3000).action == "reject"             # FR12.6: < 70 % of today's mandi price (2100)
    assert d(2200, market_price=3000).action == "counter"


def test_preferred_price_is_auto_accepted():
    assert (d(3000).action, d(3000).price) == ("accept", 3000)


def test_competing_buyer_raises_the_bar():
    r = d(2900, competing=2900)                                       # another trusted buyer already offers 2900
    assert (r.action, r.price) == ("counter", 2929) and "competing_offer" in r.notes
    assert d(2950, competing=2900).action == "accept"                 # only the best offer wins
    assert d(2900, competing=2400).action == "accept"                 # a competitor below the floor is ignored
    assert (d(3020, competing=3000).action, d(3020, competing=3000).price) == ("counter", 3030)  # above preferred


def test_no_concession_for_no_concession():
    held = d(2600, last_counter=3000, buyer_raise=0)                  # buyer didn't move: agent doesn't either
    assert held.price == 3000 and "no_concession" in held.notes
    assert d(2600, last_counter=3000, buyer_raise=100).price == 2875  # buyer moved: normal concession
    late = d(2600, last_counter=3000, buyer_raise=0, now=NOW + timedelta(days=4, hours=12))
    assert late.price < 3000                                           # last 24 h: concede anyway


def test_forecast_changes_patience():
    flat = d(2600).price
    assert d(2600, forecast_change_pct=5).price > flat > d(2600, forecast_change_pct=-5).price
    assert d(2600, forecast_change_pct=1).price == flat               # small moves are ignored


def test_low_trust_buyer_gets_no_concession_and_no_auto_accept():
    assert d(2600, score=2.0).price == 3000
    r = d(3000, score=2.0)
    assert r.action == "escalate" and r.reason == "low_trust" and r.alert_farmer


def test_auto_accept_off_and_max_rounds_escalate():
    assert d(3000, m=mandate(auto_accept_enabled=False)).reason == "auto_accept_off"
    assert d(2600, counters=za.MAX_COUNTERS).reason == "max_rounds"


def test_split_not_allowed_counters_full_quantity():
    r = d(3000, qty=20, avail=100, m=mandate(split_order_allowed=False))
    assert (r.action, r.price, r.quantity, r.reason) == ("counter", 2875, 100, "split_not_allowed")  # its own price for all 100


def test_deadline_passed_expires():
    assert d(3000, now=NOW + timedelta(days=6)).action == "expire"


def test_alerts():
    assert d(2800, m=mandate(escalation_threshold=2750)).alert_farmer
    assert not d(2700, m=mandate(escalation_threshold=2750)).alert_farmer
    # rejecting a lowball or countering in the last day is no reason to wake the farmer (the cron warns once)
    assert not d(1900, now=NOW + timedelta(days=4, hours=12)).alert_farmer
    assert not d(2600, now=NOW + timedelta(days=4, hours=12)).alert_farmer


def test_never_below_reservation_whatever_the_signals():
    rng = random.Random(7)
    for _ in range(4000):
        r = d(float(rng.randint(1500, 3500)), now=NOW - timedelta(days=5) + timedelta(hours=rng.randint(0, 239)),
              cat=rng.choice(["grains", "vegetables", "livestock"]), score=rng.choice([1.0, 3.0, 5.0]),
              competing=rng.choice([None, 2000.0, 2700.0, 3100.0]), market_price=rng.choice([None, 2200.0, 4000.0]),
              forecast_change_pct=rng.choice([None, -8.0, 0.0, 8.0]), buyer_raise=rng.choice([None, -50.0, 0.0, 80.0]),
              last_counter=rng.choice([None, 2600.0, 3000.0]))
        if r.action in ("accept", "counter"):
            assert r.price >= 2500, r


# ── side effects against a fake session ──
class FakeDB:
    def __init__(self, results, objs=None):
        self.results, self.objs, self.added, self.info = list(results), objs or {}, [], {}

    async def execute(self, _q):
        v = self.results.pop(0)
        return NS(scalar=lambda: v, all=lambda: v if isinstance(v, list) else [],
                  scalars=lambda: NS(first=lambda: v, all=lambda: v if isinstance(v, list) else []))

    async def get(self, model, id_):
        return self.objs.get((model, id_))

    def add(self, o):
        self.added.append(o)

    async def flush(self):
        for o in self.added:
            if isinstance(o, NegotiationOffer) and o.id is None:
                o.id = uuid.uuid4()

    async def refresh(self, o):
        pass

    @asynccontextmanager
    async def begin_nested(self):
        yield


def world(price, qty=20, m=None, prior=0, counters=0, paused_at=None, monkeypatch=None):
    farmer, buyer = User(id=uuid.uuid4(), phone_number="+923001112233"), User(id=uuid.uuid4(), reliability_score=4.5)
    listing = Listing(id=uuid.uuid4(), farmer_id=farmer.id, agent_auto_negotiate=True, category="grains",
                      crop_type="Wheat", quantity_available_maund=100, pickup_location="Lahore Mandi",
                      payment_methods_accepted=["jazzcash"], status="active")
    thread = NS(id=uuid.uuid4(), seller_id=farmer.id, buyer_id=buyer.id, listing_id=listing.id, status="active")
    offer = NegotiationOffer(id=uuid.uuid4(), thread_id=thread.id, proposer_id=buyer.id, offered_price_pkr=price,
                             offered_quantity_maund=qty, status="pending")
    m = m or mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5))
    # mandate, deadline-warning lookup, escalation lookup, prior agent msgs, agent counters, other buyers' offers,
    # this thread's history
    results = [m, [], paused_at] + ([0] if paused_at else []) + [prior, counters, [], []]
    db = FakeDB(results, {(User, farmer.id): farmer, (User, buyer.id): buyer})
    return db, thread, listing, offer


def msgs(db):
    return [o for o in db.added if isinstance(o, NegotiationMessage)]


def notices(db):
    return [(n.user_id, n.type) for n in db.added if isinstance(n, Notification)]


def run(db, thread, listing, offer, monkeypatch):
    async def no_market(*_):
        return None, None
    monkeypatch.setattr(za, "_market", no_market)
    return asyncio.run(za.handle_buyer_offer(db, thread, listing, offer))


def test_agent_counters_and_discloses_itself(monkeypatch):
    db, thread, listing, offer = world(2600)
    assert run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "superseded"
    counter = next(o for o in db.added if isinstance(o, NegotiationOffer))
    assert counter.proposer_id == thread.seller_id and counter.status == "pending" and counter.offered_price_pkr >= 2500
    assert all(m.by_agent and m.sender_id == thread.seller_id for m in msgs(db))
    assert "AI" in msgs(db)[0].text_content and [m.message_type for m in msgs(db)] == ["text", "offer", "text"]
    assert notices(db) == [(thread.buyer_id, "offer_received")]  # the farmer is not woken


def test_agent_accepts_and_closes_deal(monkeypatch):
    calls = []

    async def fake_create(db, thread, offer, **kw):
        calls.append(kw)
    import app.services.negotiation_service as ns
    monkeypatch.setattr(ns, "create_deal_from_offer", fake_create)
    db, thread, listing, offer = world(3000, prior=1)
    assert run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "accepted"
    (kw,) = calls
    assert kw["by_agent"] and kw["payment_method"] == "jazzcash" and kw["pickup_address"] == "Lahore Mandi"


def test_lost_race_tells_the_buyer(monkeypatch):
    async def sold(*_a, **_k):
        raise ValueError("Quantity is no longer available.")
    import app.services.negotiation_service as ns
    monkeypatch.setattr(ns, "create_deal_from_offer", sold)
    db, thread, listing, offer = world(3000, prior=1)
    db.results.append(0.0)  # fresh read of what is left
    assert run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "rejected" and notices(db) == [(thread.buyer_id, "offer_rejected")]
    assert "0 maund left" in msgs(db)[-1].text_content


def test_far_below_floor_rejected_and_floor_never_shown(monkeypatch):
    db, thread, listing, offer = world(1500, prior=1)
    assert run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "rejected" and notices(db) == [(thread.buyer_id, "offer_rejected")]
    assert "2500" not in msgs(db)[0].text_content


def test_escalation_then_pause(monkeypatch):
    m = mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5), auto_accept_enabled=False)
    db, thread, listing, offer = world(3000, m=m, prior=1)
    assert run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "pending" and notices(db) == [(thread.seller_id, "agent_escalation")]
    # a new buyer offer within 10 minutes, farmer silent -> agent stays out, farmer gets the normal notice
    db2, thread, listing, offer2 = world(3100, m=m, prior=1, paused_at=_now() - timedelta(minutes=3))
    assert not run(db2, thread, listing, offer2, monkeypatch) and offer2.status == "pending"


def test_deadline_passed_expires_the_listing(monkeypatch):
    m = mandate(created_at=_now() - timedelta(days=10), deadline=_now() - timedelta(minutes=1))
    db, thread, listing, offer = world(3000, m=m, prior=1)
    other = NS(id=uuid.uuid4(), seller_id=thread.seller_id, buyer_id=uuid.uuid4(), listing_id=listing.id, status="active")
    pend = NegotiationOffer(id=uuid.uuid4(), status="pending")
    db.results = [m, [], 1, 0, [], [], [thread, other], 3000.0, [], [pend]]  # ..., open threads, best offer, pendings
    db.objs[(User, listing.farmer_id)].preferred_language = "en"
    assert run(db, thread, listing, offer, monkeypatch)
    assert listing.status == "expired" and thread.status == other.status == "closed_by_seller"
    assert pend.status == "superseded"
    kinds = notices(db)
    assert (listing.farmer_id, "agent_expired") in kinds and (other.buyer_id, "listing_expired") in kinds
    summary = next(n for n in db.added if isinstance(n, Notification) and n.type == "agent_expired")
    assert "2 open chat(s)" in summary.body and "3000" in summary.body


def test_not_agent_mode_or_crash_leaves_it_to_the_farmer(monkeypatch):
    db, thread, listing, offer = world(2600)
    listing.agent_auto_negotiate = False
    assert not run(db, thread, listing, offer, monkeypatch)

    db, thread, listing, offer = world(2600)

    def boom(*_a, **_k):
        raise RuntimeError("bug")
    monkeypatch.setattr(za, "decide", boom)
    db.info["pending_push"] = [("x",)]
    assert not run(db, thread, listing, offer, monkeypatch)
    assert offer.status == "pending" and db.info["pending_push"] == [("x",)]


# ── coordinator after a deal ──
def test_sold_out_closes_the_other_buyers():
    listing = Listing(id=uuid.uuid4(), agent_auto_negotiate=True, quantity_available_maund=0, status="sold")
    other = NS(id=uuid.uuid4(), seller_id=uuid.uuid4(), buyer_id=uuid.uuid4(), listing_id=listing.id, status="active")
    pend = NegotiationOffer(id=uuid.uuid4(), offered_quantity_maund=20, status="pending")
    db = FakeDB([[other], [pend]])
    asyncio.run(za.after_deal(db, listing, uuid.uuid4()))
    assert other.status == "closed_by_seller" and pend.status == "superseded"
    assert notices(db) == [(other.buyer_id, "listing_sold_out")]


def test_partial_sale_withdraws_too_big_offers():
    listing = Listing(id=uuid.uuid4(), agent_auto_negotiate=True, quantity_available_maund=15, status="active")
    big, small = (NS(id=uuid.uuid4(), seller_id=uuid.uuid4(), buyer_id=uuid.uuid4(), listing_id=listing.id,
                     status="active") for _ in range(2))
    o_big = NegotiationOffer(offered_quantity_maund=40, status="pending")
    o_small = NegotiationOffer(offered_quantity_maund=10, status="pending")
    db = FakeDB([[big, small], [o_big], [o_small]])
    asyncio.run(za.after_deal(db, listing, uuid.uuid4()))
    assert o_big.status == "superseded" and o_small.status == "pending" and big.status == small.status == "active"
    assert notices(db) == [(big.buyer_id, "listing_quantity_changed")]


def test_non_agent_listing_is_left_alone():
    db = FakeDB([])
    asyncio.run(za.after_deal(db, Listing(agent_auto_negotiate=False, status="sold"), uuid.uuid4()))
    assert db.added == []


# ── languages, one-tap actions, voice text (FR12.2-12.5, 12.9) ──
import re
from app.services import zarai_agent_text as tx


def test_every_text_has_matching_placeholders_in_each_language():
    for key, d in tx.T.items():
        assert {"en", "ur"} <= d.keys(), key
        if not key.startswith("b_"):  # farmer-facing: Punjabi and Saraiki too
            assert {"pa", "skr"} <= d.keys(), key
        fields = {lang: set(re.findall(r"{(\w+)}", v)) for lang, v in d.items()}
        assert len({frozenset(f) for f in fields.values()}) == 1, (key, fields)


def test_language_names_and_fallbacks():
    assert [tx.norm(v) for v in ("Saraiki", "seraiki", "PA", "english", None, "fr")] == ["skr", "skr", "pa", "en", "ur", "ur"]
    assert tx.t("b_sold_title", "skr") == tx.T["b_sold_title"]["ur"]  # buyers: Urdu or English only


def test_escalation_alert_in_farmers_language_with_actions_and_voice(monkeypatch):
    m = mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5), auto_accept_enabled=False)
    db, thread, listing, offer = world(3000, m=m, prior=1)
    db.objs[(User, thread.seller_id)].preferred_language = "skr"
    assert run(db, thread, listing, offer, monkeypatch)
    (n,) = [n for n in db.added if isinstance(n, Notification)]
    assert n.title == tx.T["esc_title"]["skr"] and "3000" in n.body
    assert n.data_json["offer_id"] == str(offer.id) and n.data_json["actions"] == "accept,reject,counter"
    assert n.data_json["voice_text"] == n.body and n.data_json["lang"] == "skr"
    # the push is English then Urdu (app team's 07); the translated reason is in each side's own language
    (_, title, body, data), = [p for p in db.info["pending_push"] if p[0] == thread.seller_id]
    assert title == f'{tx.T["esc_title"]["en"]} · {tx.T["esc_title"]["ur"]}'
    assert data["body_en"] in body and data["body_ur"] in body and body.index(data["body_en"]) == 0
    assert "{" not in body and data["voice_text"] == n.body and data["lang"] == "skr"


def test_counter_alert_has_no_actions_and_buyer_gets_urdu(monkeypatch):
    m = mandate(created_at=_now() - timedelta(days=5), deadline=_now() + timedelta(days=5), escalation_threshold=2600)
    db, thread, listing, offer = world(2600, m=m, prior=1)
    db.objs[(User, thread.buyer_id)].preferred_language = "pa"
    assert run(db, thread, listing, offer, monkeypatch)
    by_type = {n.type: n for n in db.added if isinstance(n, Notification)}
    assert "actions" not in by_type["agent_escalation"].data_json  # the agent countered: nothing to accept
    assert by_type["offer_received"].title == tx.T["b_counter_title"]["ur"]


def test_mandate_confirmation_in_pakistan_time():
    m = mandate(deadline=datetime(2026, 12, 5, 19, 0), escalation_threshold=None, split_order_allowed=False)
    en = tx.mandate_confirmation(m, "Wheat", None, "en")
    assert "06-12-2026 00:00" in en and "Rs. 3000" in en and "Rs. 2500" in en and "Split orders: no" in en
    assert "Second contact: no" in en and tx.mandate_confirmation(m, "Wheat", "+923001234567", "pa").count("+923001234567") == 1


def test_log_summary():
    assert za.log_summary("offer", "buyer", "Ali", 2700.0, 10.0, "x", "en") == "Ali offered Rs. 2700/maund for 10 maund"
    assert za.log_summary("offer", "farmer", "Ali", 2700.0, 10.0, "x", "ur").startswith("آپ نے")
    assert za.log_summary("text", "agent", "Ali", None, None, "hello", "pa") == "hello"


def test_unanswered_alert_goes_to_second_contact_once():
    farmer = User(id=uuid.uuid4(), full_name="Rana", phone_number="+923001112233", preferred_language="en")
    contact = User(id=uuid.uuid4(), preferred_language="en")
    listing = Listing(id=uuid.uuid4(), farmer_id=farmer.id, crop_type="Wheat")
    esc = Notification(id=uuid.uuid4())
    db = FakeDB([contact, [esc]], {(User, farmer.id): farmer, (User, contact.id): contact})
    assert asyncio.run(za.forward_unanswered(db, listing, NS(secondary_contact_phone="+923009998877"), _now())) == 1
    (n,) = [n for n in db.added if isinstance(n, Notification)]
    assert (n.user_id, n.type) == (contact.id, "agent_escalation_forwarded")
    assert "Rana" in n.title and "+923001112233" in n.body and n.data_json["escalation_id"] == str(esc.id)
    # no second contact -> nothing, and no query
    db = FakeDB([])
    assert asyncio.run(za.forward_unanswered(db, listing, NS(secondary_contact_phone=None), _now())) == 0


def test_deadline_warning():
    farmer = User(id=uuid.uuid4(), preferred_language="en")
    listing = Listing(id=uuid.uuid4(), farmer_id=farmer.id, crop_type="Wheat")
    db = FakeDB([[listing], 2800.0], {(User, farmer.id): farmer})
    assert asyncio.run(za.warn_deadlines(db, _now())) == 1
    (n,) = [n for n in db.added if isinstance(n, Notification)]
    assert n.type == "agent_escalation" and n.data_json["reason"] == "deadline_near" and "Rs. 2800/maund" in n.body

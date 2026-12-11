# Module 12 deep test (2026-11-30): fairness to the farmer AND the buyer, with mandate shapes and mandi prices
# taken from the live database. The end-to-end run against the live DB is tests/test_zarai_agent_live.py.
import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from app.models.listing import Listing
from app.models.negotiation_offer import NegotiationOffer
from app.models.user import User
from app.services import zarai_agent as za
from app.services.zarai_agent import Signals
from tests.test_zarai_agent import NOW, FakeDB, _now, d, mandate


def test_crop_beats_a_wrong_category():
    # live data has Rice filed under "vegetables" and "livestock": rice stores, so it holds the price like grain
    rice = za.decide(2600, 20, 100, mandate(), "vegetables", 5.0, NOW, 0, Signals(), crop="Rice")
    assert rice.price == d(2600, cat="grains").price == 2875
    assert za.beta_for("grains", None, "Basmati Rice") == 0.5
    assert za.beta_for("grains", None, "Sugarcane") == 2.0        # cut cane must reach the mill within days
    assert za.beta_for("vegetables", None, "Unknown Crop") == 2.0  # unknown crop: the category decides


def test_stale_mandate_is_lifted_to_the_market():
    # live data: wheat mandates from October ask 3920-4360 while today's Punjab median is Rs 5560
    m = mandate(reservation_price=3920.0, preferred_price=4360.0)
    r = d(4360, m=m, market_price=5560)
    assert (r.action, r.price) == ("counter", 4448) and "market_price" in r.notes  # 80 % of 5560
    assert d(4448, m=m, market_price=5560).action == "accept"
    assert d(4360, m=m).action == "accept"                         # no market data: the mandate rules
    assert d(2600, market_price=3000).price == 2875                # market below the mandate changes nothing


def test_agent_never_raises_its_own_ask_without_a_reason():
    first = d(2600, forecast_change_pct=-8)                        # forecast falling: concede faster
    later = d(2650, forecast_change_pct=8, last_counter=first.price, buyer_raise=50)  # now rising
    assert later.price <= first.price
    assert d(first.price, forecast_change_pct=8, last_counter=first.price, buyer_raise=50).action == "accept"
    # the farmer countered by hand at 2600: the agent doesn't ask 2875 afterwards
    assert d(2550, last_counter=2600, buyer_raise=50).price == 2600
    # a better offer from another buyer may lift it (and the buyer is told why)
    lifted = d(2600, last_counter=2700, buyer_raise=50, competing=2900)
    assert lifted.price == 2929 and "competing_offer" in lifted.notes
    # the agent's own word stands even when the market floor rose since it was given
    m = mandate(reservation_price=3920.0, preferred_price=4360.0)
    assert d(4400, m=m, market_price=5560, last_counter=4400, buyer_raise=40).action == "accept"


def test_leftover_too_small_to_sell():
    def go(qty):
        return za.decide(3000, qty, 100, mandate(), "grains", 5.0, NOW, 0, Signals(), min_lot=10)
    assert (go(95).action, go(95).quantity, go(95).reason) == ("counter", 100, "leftover_too_small")
    assert go(90).action == go(100).action == "accept"


def test_competing_offer_is_each_buyers_latest_and_must_cover_the_quantity(monkeypatch):
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [(a, 2800.0, 60.0, "superseded"),  # A's latest offer (newest first) ...
            (a, 2950.0, 60.0, "superseded"),  # ... A came down from 2950, so 2950 no longer stands
            (b, 3100.0, 5.0, "pending"),      # B wants 5 maund: no alternative to selling 50
            (c, 3200.0, 60.0, "rejected")]    # C's offer was rejected
    listing = Listing(id=uuid.uuid4(), quantity_available_maund=100, crop_type="Wheat")
    thread = NS(id=uuid.uuid4(), buyer_id=uuid.uuid4(), seller_id=uuid.uuid4())
    offer = NegotiationOffer(id=uuid.uuid4(), offered_price_pkr=2700, offered_quantity_maund=50)

    async def no_market(*_):
        return None, None
    monkeypatch.setattr(za, "_market", no_market)
    s = asyncio.run(za._signals(FakeDB([rows, []]), thread, listing, mandate(), offer))
    assert s.competing == 2800


def _accept_world(m, status="active"):
    farmer = User(id=uuid.uuid4(), phone_number="+923001112233")
    buyer = User(id=uuid.uuid4(), reliability_score=5.0)
    listing = Listing(id=uuid.uuid4(), farmer_id=farmer.id, agent_auto_negotiate=True, status=status)
    thread = NS(id=uuid.uuid4(), seller_id=farmer.id, buyer_id=buyer.id, listing_id=listing.id)
    counter = NegotiationOffer(id=uuid.uuid4(), proposer_id=farmer.id)
    db = FakeDB([1, m], {(Listing, listing.id): listing, (User, buyer.id): buyer, (User, farmer.id): farmer})
    return db, thread, counter, buyer


def test_buyer_accepting_a_counter_after_the_deadline_is_left_to_the_farmer():
    late = mandate(created_at=_now() - timedelta(days=10), deadline=_now() - timedelta(hours=1))
    db, thread, counter, buyer = _accept_world(late)
    assert asyncio.run(za.on_offer_accepted(db, thread, counter, buyer.id)) is False


def test_lost_race_on_accepting_a_counter_fails_the_whole_accept(monkeypatch):
    async def sold(*_a, **_k):
        raise ValueError("Quantity is no longer available.")
    import app.services.negotiation_service as ns
    monkeypatch.setattr(ns, "create_deal_from_offer", sold)
    db, thread, counter, buyer = _accept_world(mandate(created_at=_now() - timedelta(days=1),
                                                      deadline=_now() + timedelta(days=1)))
    with pytest.raises(ValueError, match="another buyer just bought"):
        asyncio.run(za.on_offer_accepted(db, thread, counter, buyer.id))
    # already sold / expired when the buyer taps accept: a clear refusal, not a hollow "accepted"
    for status, msg in (("sold", "another buyer just bought"), ("expired", "no longer for sale")):
        db, thread, counter, buyer = _accept_world(mandate(created_at=_now() - timedelta(days=1),
                                                           deadline=_now() + timedelta(days=1)), status)
        with pytest.raises(ValueError, match=msg):
            asyncio.run(za.on_offer_accepted(db, thread, counter, buyer.id))


def test_mandate_request_validation():
    from pydantic import ValidationError
    from app.schemas.listing import MandateCreateRequest
    pk = (datetime.now(timezone(timedelta(hours=5))) + timedelta(days=3)).replace(microsecond=0)
    base = dict(reservation_price=2500, preferred_price=3000, deadline=pk.isoformat())  # app sends "+05:00"
    r = MandateCreateRequest(**base)
    assert r.deadline.tzinfo is None and r.deadline == pk.astimezone(timezone.utc).replace(tzinfo=None)
    for bad in (dict(min_buyer_score=6), dict(min_buyer_score=-1), dict(escalation_threshold=0),
                dict(preferred_price=2000)):
        with pytest.raises(ValidationError):
            MandateCreateRequest(**{**base, **bad})


def test_fairness_simulation():
    """20 000 random negotiations over real mandate shapes (Wheat 3920/4360 vs mandi 5560, Potato 3800/4220 vs
    2800, Masoor 10800/12000 vs 8200, Maize 2200/2440 vs 2755) and a synthetic one. Buyers raise, stall or drop,
    forecasts flip, the market wobbles, rivals come and go. Checked on every round:
      farmer: never below the reservation; never sells on its own under 80 % of the market unless it is the
              agent's own earlier word;
      buyer:  a counter is never below the buyer's own offer; the ask never rises without a better rival bid;
              offering what the agent last asked closes the deal; the buyer's quantity is kept unless a stated
              rule (full lot only / leftover too small) needs all of it."""
    rng = random.Random(12)
    shapes = [(3920, 4360, 5560), (3800, 4220, 2800), (2500, 3000, None), (10800, 12000, 8200), (2200, 2440, 2755)]
    checked = 0
    for _ in range(20000):
        res, pref, mkt = rng.choice(shapes)
        m = mandate(reservation_price=float(res), preferred_price=float(pref), split_order_allowed=rng.random() < .7)
        cat = rng.choice(["grains", "vegetables", "livestock"])
        avail, lot = rng.choice([100.0, 40.0]), rng.choice([0.0, 5.0, 10.0])
        offer, last, prev = round(rng.uniform(.6, 1.1) * pref), None, None
        t = NOW - timedelta(days=5)
        for rnd in range(8):
            t += timedelta(hours=rng.randint(1, 30))
            market = mkt and mkt * rng.uniform(.95, 1.05)
            competing = rng.choice([None, None, None, rng.uniform(.9, 1.1) * pref])
            qty = rng.choice([avail, avail / 2, 20.0])
            s = Signals(competing=competing, market_price=market, forecast_change_pct=rng.choice([None, -8.0, 8.0]),
                        buyer_raise=None if prev is None else offer - prev, last_counter=last)
            r = za.decide(offer, qty, avail, m, cat, 5.0, t, rnd, s, min_lot=lot)
            if r.action == "expire":
                break
            checked += 1
            if r.action in ("accept", "counter"):
                assert r.price >= res, (r, offer)
            if r.action == "accept":
                assert (r.price, r.quantity) == (offer, qty)
                assert not market or offer >= za.MARKET_SELL_RATIO * market or (last and offer >= last), (r, market)
            if r.action == "counter":
                assert r.price >= offer or r.quantity != qty   # a full-lot counter quotes the agent's own price
                assert r.quantity == qty or r.reason in ("split_not_allowed", "leftover_too_small")
                if last and "competing_offer" not in r.notes:
                    assert r.price <= max(last, res), (r, last)
            full_lot_rule = (not m.split_order_allowed and qty < avail) or 0 < avail - qty < lot
            if last and offer >= max(last, res) and not full_lot_rule and "competing_offer" not in r.notes \
                    and r.action != "reject":
                assert r.action == "accept", (r, last, offer)
            if r.action == "counter":
                last = r.price
            prev, offer = offer, max(1.0, offer + rng.choice([-50, 0, 0, 40, 120, 300]))
    assert checked > 50000

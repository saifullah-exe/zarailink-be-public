"""Saved searches, price alerts, reviews, ZaraiAgent price suggestion, 48 h offer expiry, disease phone result
(added 2026-12-06). Pure logic plus the two notifiers on a fake session."""
import asyncio
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.v1.disease import _phone_result
from app.models.user import User
from app.services import market_watch as mw, notice_text
from app.services.deal_service import review_average
from app.services.listing_service import suggest_prices
from app.services.listing_rules import crop_names
from app.services.negotiation_service import offer_expired


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class FakeSession:
    def __init__(self, rows, users):
        self.rows, self.users, self.added, self.info = rows, users, [], {}

    async def execute(self, _stmt):
        return FakeResult(self.rows)

    async def get(self, model, id_):
        return self.users.get(id_) if model is User else None

    def add(self, obj):
        self.added.append(obj)


def _user(lang="en", district=None):
    return SimpleNamespace(id=uuid.uuid4(), preferred_language=lang, district=district)


def _search(**kw):
    return SimpleNamespace(**{"user_id": uuid.uuid4(), "crop_type": "Maize", "district": None,
                              "max_price_pkr": None, "min_quantity_maund": None, **kw})


def test_search_matches_crop_alias_district_price_and_quantity():
    corn = crop_names("Corn")  # Corn = Maize
    assert mw.search_matches(_search(), corn, "Okara", 2500, 40)
    assert mw.search_matches(_search(district="okara"), corn, "Okara ", 2500, 40)
    assert not mw.search_matches(_search(district="Sahiwal"), corn, "Okara", 2500, 40)
    assert not mw.search_matches(_search(district="Okara"), corn, None, 2500, 40)
    assert mw.search_matches(_search(max_price_pkr=2500), corn, None, 2500, 40)
    assert not mw.search_matches(_search(max_price_pkr=2499), corn, None, 2500, 40)
    assert not mw.search_matches(_search(min_quantity_maund=50), corn, None, 2500, 40)
    assert not mw.search_matches(_search(crop_type="Wheat"), corn, None, 2500, 40)


def test_notify_matches_once_per_buyer_and_bilingual_push():
    farmer, buyer, other = _user(district="Okara"), _user("ur"), _user()
    rows = [_search(user_id=buyer.id), _search(user_id=buyer.id, district="Okara"),  # two hits, one push
            _search(user_id=other.id, max_price_pkr=100)]                             # too cheap: no push
    db = FakeSession(rows, {u.id: u for u in (farmer, buyer, other)})
    listing = SimpleNamespace(id=uuid.uuid4(), farmer_id=farmer.id, crop_type="Maize", unit_price_pkr=2500,
                              quantity_available_maund=40)
    assert asyncio.run(mw.notify_matches(db, listing)) == 1
    (uid, title, body, data), = db.info["pending_push"]
    assert uid == buyer.id and data["type"] == "listing_match" and data["listing_id"] == str(listing.id)
    assert title.startswith("New Maize listing for you · ") and body.startswith("40 maund at Rs. 2500/maund")
    assert db.added[0].title == notice_text.t("listing_match_title", "ur", crop="Maize")  # in-app: reader's language


def test_crossed():
    assert mw.crossed("above", 3000, 3000) and not mw.crossed("above", 2999, 3000)
    assert mw.crossed("below", 2900, 3000) and not mw.crossed("below", 3001, 3000)


def test_check_alerts_fires_once_on_fresh_price(monkeypatch):
    today = date(2026, 12, 6)
    monkeypatch.setattr(mw.mi, "pk_today", lambda: today)
    days = {None: today, "Okara": today - timedelta(days=10)}  # Okara's last price is too old to act on
    monkeypatch.setattr(mw.mi, "_latest_day", lambda db, crop, d=None: _async(days[d]))
    monkeypatch.setattr(mw.mi, "_daily", lambda db, crop, s, e, d=None: _async([(s, 3100.0, 3000, 3200, 5)]))
    u = _user("pa")
    up = SimpleNamespace(id=uuid.uuid4(), user_id=u.id, crop_type="Wheat", district=None, direction="above",
                         target_price_pkr=3000, triggered_on=None, triggered_price_pkr=None)
    down = SimpleNamespace(**{**vars(up), "id": uuid.uuid4(), "direction": "below"})
    stale = SimpleNamespace(**{**vars(up), "id": uuid.uuid4(), "district": "Okara"})
    db = FakeSession([up, down, stale], {u.id: u})
    assert asyncio.run(mw.check_alerts(db)) == 1
    assert up.triggered_on == today and up.triggered_price_pkr == 3100.0
    assert down.triggered_on is None and stale.triggered_on is None
    assert db.added[0].body.startswith("پنجاب:")  # Punjabi reader, no district -> Punjab in their script
    (_, title, body, data), = db.info["pending_push"]
    assert data["type"] == "price_alert" and title.startswith("Wheat price is up") and body.startswith("Punjab:")


async def _async(v):
    return v


def test_price_alert_district_must_be_a_punjab_market_district():
    assert mw._district_or_422("  ") is None
    some = next(iter(mw.PUNJAB_DISTRICTS))
    assert mw._district_or_422(some.upper()) == some
    with pytest.raises(HTTPException) as e:
        mw._district_or_422("Karachi")
    assert e.value.status_code == 422


def test_review_average_needs_three_reviews():
    assert review_average(2, 4.5) is None
    assert review_average(3, 4.3333) == 4.33
    assert review_average(0, None) is None


def test_suggest_prices():
    s = suggest_prices(4000, 3000.0, 4.0)
    assert s["basis"] == "market" and s["suggested_reservation_price"] == 2850
    assert s["suggested_preferred_price"] == 4000  # the asking price is the highest
    s = suggest_prices(2900, 3000.0, 8.0)
    assert s["suggested_preferred_price"] == 3240  # next week's forecast beats median + 5% (3150)
    s = suggest_prices(3333, None, None)
    assert s == {"market_price": None, "forecast_change_pct": None, "basis": "asking_price",
                 "suggested_reservation_price": 3000.0, "suggested_preferred_price": 3330.0}
    for s in (suggest_prices(4000, 3000.0, -20.0), suggest_prices(100, 3000.0, None)):
        assert s["suggested_reservation_price"] < s["suggested_preferred_price"]


def test_offer_expires_after_48_hours_only_while_pending():
    now = datetime(2026, 12, 6, 12)
    assert offer_expired("pending", now - timedelta(hours=48), now)
    assert not offer_expired("pending", now - timedelta(hours=47, minutes=59), now)
    assert not offer_expired("accepted", now - timedelta(days=5), now)


def test_offer_expired_notice_in_every_language():
    for lang in ("en", "ur", "pa", "skr"):
        assert "48" in notice_text.t("offer_expired_body", lang, p=3000, q=40)


def test_detect_without_the_phone_result_is_refused():
    with pytest.raises(HTTPException) as e:
        _phone_result(None, None, None, None, None, None)
    assert e.value.status_code == 422
    assert _phone_result("Wheat___Yellow_Rust", "Yellow Rust", 0.9, None, "on_device", False)["confidence"] == 0.9

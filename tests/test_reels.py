"""Pure unit tests for ZaraiReels: no DB, no network, no Redis."""
import re
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.reel import ReelCreate
from app.services import reel_ranking as rr
from app.services import storage_service as ss
from app.services.reel_service import PUBLIC_ID_RE_TEMPLATE
from app.services.reel_tags import DISEASE_TAG_RE, SEASON_TOPICS, slugify_disease

NOW = datetime(2026, 10, 7, 12, 0, 0)
CTX = rr.UserContext(
    crops=frozenset({"wheat"}),
    disease_tags=frozenset({"disease:leaf_rust"}),
    season_topics=frozenset(SEASON_TOPICS[10]),
)


def cand(crops=(), topics=(), likes=0, saves=0, shares=0, views=0, age_days=0.0, contributor=None):
    return rr.Candidate(uuid.uuid4(), contributor or uuid.uuid4(), tuple(crops), tuple(topics),
                        likes, saves, shares, views, NOW - timedelta(days=age_days))


A = cand(["wheat"], ["disease:leaf_rust", "rabi"], 40, 10, 5, 300, 20)
B = cand(["rice"], ["irrigation", "kharif"], 2, 0, 0, 15, 1)


def test_worked_example():
    a, b = rr.score(A, CTX, NOW), rr.score(B, CTX, NOW)
    assert a == pytest.approx(10.89, abs=0.01)
    assert b == pytest.approx(2.39, abs=0.01)
    assert a > b
    assert rr.score(A, CTX, NOW, seen_pct=90) == pytest.approx(2.18, abs=0.01)
    assert rr.score(A, CTX, NOW, seen_pct=90) < b


def test_cold_start():
    empty = rr.UserContext()
    cs = [cand(likes=i, views=10, age_days=i) for i in range(5)]
    scores = [rr.score(c, empty, NOW) for c in cs]
    assert all(0 < s < 10 for s in scores)
    order = rr.rank(cs, empty, {}, uuid.uuid4(), NOW, "2026-10-07")
    assert sorted(order) == sorted(c.id for c in cs)


def test_seen_factors():
    assert rr.seen_factor(None) == 1.0
    assert rr.seen_factor(50) == 0.5
    assert rr.seen_factor(85) == 0.2


def test_jitter_stability():
    u, r = uuid.uuid4(), uuid.uuid4()
    j = rr.jitter(u, r, "2026-10-07")
    assert j == rr.jitter(u, r, "2026-10-07")
    assert 0 <= j < 0.3
    assert any(rr.jitter(u, r, f"2026-10-{d:02d}") != j for d in range(8, 20))


def test_diversify():
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    items = [(i, c) for i, c in enumerate([c1, c1, c1, c2])]
    out = rr.diversify(items)
    assert sorted(out) == sorted(items)
    cs = [c for _, c in out]
    assert not any(cs[i] == cs[i + 1] == cs[i + 2] for i in range(len(cs) - 2))


def test_season_map():
    assert set(SEASON_TOPICS) == set(range(1, 13))
    assert {"rabi", "sowing"} <= SEASON_TOPICS[10]


def test_slugify_disease():
    assert slugify_disease("Leaf Rust") == "disease:leaf_rust"
    s = slugify_disease("  Early-Blight (Tomato) ")
    assert s == "disease:early_blight_tomato"
    assert DISEASE_TAG_RE.match(s)


def test_soil_topics():
    assert rr.soil_topics(5.0, 5.0, "low") == {"soil_health", "salinity", "organic"}
    assert rr.soil_topics(None, None, None) == frozenset()


def test_tag_validation():
    ok = ReelCreate(public_id="x", title="Wheat tips", crop_tags=["WHEAT ", "wheat"], topic_tags=["disease:leaf_rust"])
    assert ok.crop_tags == ["wheat"]
    for bad in (
        dict(crop_tags=["unicorn"]),
        dict(crop_tags=["wheat", "rice", "cotton", "maize", "potato", "onion"]),
        dict(topic_tags=["not a tag"]),
        dict(),  # zero tags
    ):
        with pytest.raises(ValidationError):
            ReelCreate(public_id="x", title="Wheat tips", **bad)


def test_cursor_round_trip():
    ts, id_ = datetime(2026, 10, 7, 1, 2, 3, 456789), uuid.uuid4()
    assert rr.decode_cursor(rr.encode_cursor(ts, id_)) == (ts, id_)
    with pytest.raises(HTTPException) as e:
        rr.decode_cursor("garbage!!")
    assert e.value.status_code == 400
    assert rr.parse_feed_cursor("f10") == 10
    assert rr.parse_feed_cursor(None) == 0
    for bad in ("fx", "f-1", "10", "f12345"):
        with pytest.raises(HTTPException):
            rr.parse_feed_cursor(bad)


def test_escape_like():
    assert rr.escape_like("50%_off\\") == "50\\%\\_off\\\\"


def test_public_id_ownership():
    uid = uuid.uuid4()
    rx = re.compile(PUBLIC_ID_RE_TEMPLATE.format(user_id=re.escape(str(uid))))
    good = f"zarailink/reels/{uid}/{'a1' * 16}"
    assert rx.match(good)
    for bad in (
        f"zarailink/reels/{uuid.uuid4()}/{'a1' * 16}",
        f"zarailink/reels/{uid}/../{'a1' * 16}",
        f"{good}/extra",
        f"zarailink/reels/{uid}/{'A1' * 16}",
    ):
        assert not rx.match(bad)


def test_playback_url_matches_eager_transformation():
    url = ss.build_playback_url("zarailink/reels/u/abc")
    for part in ("c_limit", "h_854", "w_854", "q_auto"):
        assert part in url

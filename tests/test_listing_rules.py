# App team's 2026-12-05 issues: listing limits, crop alias, province/district check, UTC "Z", language tags, OTP, deal phone.
import pytest
from pydantic import ValidationError

from app.core.utc import add_z
from app.schemas.deal import DealResponse
from app.schemas.listing import ListingCreateRequest, ListingUpdateRequest
from app.services import listing_rules as r
from app.services.zarai_agent_text import norm

BASE = dict(crop_type="Corn", category="grains", quantity_maund=10, min_partition_size_maund=3,
            unit_price_pkr=5000, quality_grade="Standard")


def test_quantity_limits():
    assert ListingCreateRequest(**BASE).quantity_maund == 10
    for q in (1.9, 2.99, 100_001):
        with pytest.raises(ValidationError):
            ListingCreateRequest(**{**BASE, "quantity_maund": q})
    assert ListingCreateRequest(**{**BASE, "quantity_maund": 3}).quantity_maund == 3
    assert ListingCreateRequest(**{**BASE, "quantity_maund": 100_000})


def test_corn_is_maize():
    assert ListingCreateRequest(**BASE).crop_type == "Maize"
    assert r.canonical_crop("  corn ") == "Maize" and r.canonical_crop("Wheat") == "Wheat"
    assert set(r.crop_names("Maize")) == {"maize", "corn"} == set(r.crop_names("corn"))


def test_province_district_check():
    with pytest.raises(ValidationError, match="Kalam is in Khyber Pakhtunkhwa"):
        ListingCreateRequest(**{**BASE, "pickup_location": "Kalam, Balochistan"})
    with pytest.raises(ValidationError):
        ListingUpdateRequest(pickup_location="Faisalabad, Sindh")
    for ok in ("Faisalabad, Punjab", "Chak 5, Faisalabad, Punjab", "Islamabad, Federal", "Swat, KPK", "Somewhere",
               "Farm road", None):
        r.check_location(ok)
    assert r.province_of("Federal") == r.province_of("Islamabad") == "Islamabad"


def test_update_sends_only_given_fields():
    u = ListingUpdateRequest(unit_price_pkr=5400)
    assert u.model_dump(exclude_unset=True) == {"unit_price_pkr": 5400}
    with pytest.raises(ValidationError):
        ListingUpdateRequest(quantity_maund=1)


def test_utc_z():
    body = (b'{"a":"2026-12-05T08:15:26.828509","b":"2026-12-05T08:15:26Z","c":"2026-12-05T08:15:26+05:00",'
            b'"d":"2026-12-05","e":"hello 2026-12-05T08:15:26"}')
    out = add_z(body)
    assert b'"2026-12-05T08:15:26.828509Z"' in out and out.count(b"Z") == 2          # a, b (b unchanged)
    assert b'+05:00"' in out and b'"2026-12-05"' in out and b'hello 2026-12-05T08:15:26"' in out


def test_language_with_region_suffix():
    assert norm("en-US") == norm("en_PK") == norm("EN") == "en"
    assert norm("ur-PK") == "ur" and norm("Saraiki") == "skr" and norm("xx") == "ur" and norm(None) == "ur"


def test_deal_response_has_buyer_phone():
    f = DealResponse.model_fields
    assert "buyer_phone_for_coordination" in f and "farmer_phone_for_coordination" in f

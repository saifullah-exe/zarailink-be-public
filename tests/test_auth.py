# Auth tests
import asyncio
from types import SimpleNamespace

from app.services.auth import _find_user_by_phone, hash_password, verify_password


class FakeSession:
    """Returns the given rows for any query, like `session.execute(...).scalars().all()`."""

    def __init__(self, rows):
        self.rows = rows

    async def execute(self, _stmt):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.rows))


def find(rows, phone="+923001234567"):
    return asyncio.run(_find_user_by_phone(FakeSession(rows), phone))


def test_no_match_returns_none():
    assert find([]) is None


def test_trigger_row_without_plus_is_found_and_normalised():
    legacy = SimpleNamespace(phone_number="923001234567")
    assert find([legacy]) is legacy
    assert legacy.phone_number == "+923001234567"


def test_exact_match_preferred_and_left_untouched():
    exact = SimpleNamespace(phone_number="+923001234567")
    legacy = SimpleNamespace(phone_number="923001234567")
    assert find([legacy, exact]) is exact
    assert legacy.phone_number == "923001234567"


def test_password_hash_roundtrip_and_rejections():
    h = hash_password("Kisan!2026")
    assert h.startswith("scrypt$") and "Kisan" not in h
    assert verify_password("Kisan!2026", h)
    assert not verify_password("kisan!2026", h)          # case-sensitive
    assert hash_password("Kisan!2026") != h               # fresh salt every time
    for stored in (None, "", "garbage", "md5$aa$bb", "scrypt$zz$yy"):
        assert not verify_password("Kisan!2026", stored)  # legacy/malformed never matches

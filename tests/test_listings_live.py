# Listing edit / pause / delete / expiry, the market count rule, stock release on cancel and the buyer's phone on a deal,
# against the LIVE database through the service functions the routes call. One transaction, ROLLED BACK. Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_listings_live.py -v -s
import asyncio
import os
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models.deal import Deal
from app.models.listing import Listing
from app.models.negotiation_thread import NegotiationThread
from app.models.user import User
from app.schemas.deal import DealResponse, DealStatusUpdateRequest
from app.schemas.listing import ListingCreateRequest, ListingUpdateRequest
from app.services import deal_service, listing_rules, listing_service, market_insights_service

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1", reason="set ZARAI_LIVE_DB=1 (live DB, rolled back)")


def test_listing_lifecycle():
    async def main():
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        async with engine.connect() as conn:
            outer = await conn.begin()
            db = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
            try:
                await body(db)
            finally:
                await db.close()
                await outer.rollback()
        await engine.dispose()

    async def body(db):
        farmer = (await db.execute(select(User).where(User.roles.any("farmer")).limit(1))).scalars().first()
        buyer = (await db.execute(select(User).where(User.roles.any("buyer"), User.id != farmer.id).limit(1))).scalars().first()
        data = ListingCreateRequest(crop_type="Corn", category="grains", quantity_maund=10, min_partition_size_maund=3,
                                    unit_price_pkr=5000, quality_grade="Standard", pickup_location="Faisalabad, Punjab",
                                    expected_harvest_dt=date.today() + timedelta(days=10))
        li = await listing_service.create_listing(farmer.id, data, False, None, db)
        assert li.crop_type == "Maize" and li.status == "draft"
        li = await listing_service.activate_listing(li.id, farmer.id, db)
        assert li.status == "active"

        li = await listing_service.update_listing(li.id, farmer.id, ListingUpdateRequest(unit_price_pkr=5400, quantity_maund=12), db)
        assert li.unit_price_pkr == 5400 and li.quantity_available_maund == 12
        with pytest.raises(ValueError):                                   # min order above the stock
            await listing_service.update_listing(li.id, farmer.id, ListingUpdateRequest(min_partition_size_maund=50), db)

        # the market count and the browse rule agree: a pausable listing leaves both
        n_before = sum(r["active_listings"] for r in await market_insights_service.listing_summary(db))
        li = await listing_service.set_paused(li.id, farmer.id, True, db)
        assert li.status == "paused"
        assert sum(r["active_listings"] for r in await market_insights_service.listing_summary(db)) == n_before - 1
        li = await listing_service.set_paused(li.id, farmer.id, False, db)
        assert li.status == "active"

        # a confirmed deal reserves stock, cancelling gives it back
        th = NegotiationThread(listing_id=li.id, buyer_id=buyer.id, seller_id=farmer.id)
        db.add(th)
        await db.flush()
        deal = Deal(listing_id=li.id, thread_id=th.id, farmer_id=farmer.id, buyer_id=buyer.id, agreed_price=5400,
                    agreed_quantity=12, status="confirmed")
        db.add(deal)
        li.quantity_available_maund, li.status = 0, "sold"
        await db.flush()
        d = await deal_service.get_deal_by_id(deal.id, farmer.id, db)
        assert DealResponse.model_validate(d).buyer_phone_for_coordination == buyer.phone_number
        with pytest.raises(ValueError, match="deal in progress"):
            await listing_service.delete_listing(li.id, farmer.id, db)
        await deal_service.update_deal_status(deal.id, farmer.id, DealStatusUpdateRequest(status="cancelled"), db)
        await db.refresh(li)
        assert li.quantity_available_maund == 12 and li.status == "active"

        # expiry
        li.expected_harvest_dt = date.today() - timedelta(days=3)
        await db.flush()
        assert await listing_rules.expire_due(db) >= 1
        await db.refresh(li)
        assert li.status == "expired"

        await listing_service.delete_listing(li.id, farmer.id, db)
        assert li.id not in [x.id for x in await listing_service.get_farmer_listings(farmer.id, None, db)]

    asyncio.run(main())

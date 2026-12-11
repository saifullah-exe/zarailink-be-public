# Module 12 end-to-end against the LIVE database (real farmers, real buyers, today's real Punjab mandi prices),
# through the same service functions the API routes call. Every scenario runs inside one transaction that is
# ROLLED BACK at the end (service commits only release a savepoint), and no push is ever sent (pushes go out
# from get_db, which is not used here). Off by default:
#     ZARAI_LIVE_DB=1 venv/Scripts/python.exe -m pytest tests/test_zarai_agent_live.py -v -s
import asyncio
import math
import os
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.models.deal import Deal
from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.negotiation_thread import NegotiationThread
from app.models.notification import Notification
from app.models.user import User
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.schemas.negotiation import ConfirmDealRequest, SendOfferRequest
from app.services import negotiation_service as ns
from app.services import zarai_agent as za
from app.services import zarai_agent_text as tx

pytestmark = pytest.mark.skipif(os.getenv("ZARAI_LIVE_DB") != "1",
                                reason="set ZARAI_LIVE_DB=1 to run against the live DB (rolled back)")


def live(fn):
    def test(monkeypatch):
        async def no_cache(*_):  # don't touch the live Redis cache from a test
            return None
        monkeypatch.setattr(ns, "_invalidate_listing_cache", no_cache)

        async def main():
            engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
            async with engine.connect() as conn:
                outer = await conn.begin()
                db = AsyncSession(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
                try:
                    print(f"\n── {fn.__name__} ──")
                    await fn(db)
                finally:
                    await db.close()
                    await outer.rollback()
            await engine.dispose()
        asyncio.run(main())
    test.__name__ = fn.__name__
    return test


# ── helpers ──
async def people(db, buyers=3, farmer_lang="ur"):
    farmer = (await db.execute(select(User).where(User.roles.any("farmer"), User.phone_number.isnot(None))
                               .order_by(User.created_at).limit(1))).scalars().first()
    bs = (await db.execute(select(User).where(User.roles.any("buyer"), User.phone_number.isnot(None),
                                              User.id != farmer.id).order_by(User.created_at).limit(buyers))).scalars().all()
    assert farmer and len(bs) == buyers, "the live DB needs a farmer and buyers"
    farmer.preferred_language = farmer_lang
    for b in bs:
        b.reliability_score, b.preferred_language = 5.0, "ur"
    await db.flush()
    return farmer, bs


async def agent_listing(db, farmer, crop="Rice", category="grains", qty=100.0, lot=10.0, res=2500.0, pref=3000.0,
                        days_in=5, days_left=5, split=True, auto=True, min_score=3.0, threshold=None, contact=None):
    now = za.utcnow()
    listing = Listing(farmer_id=farmer.id, crop_type=crop, category=category, quantity_maund=qty,
                      quantity_available_maund=qty, min_partition_size_maund=lot, unit_price_pkr=pref,
                      quality_grade="A", pickup_location="Test Mandi", payment_methods_accepted=["jazzcash"],
                      status="active", agent_auto_negotiate=True)
    db.add(listing)
    await db.flush()
    m = ZaraiAgentMandate(listing_id=listing.id, farmer_id=farmer.id, reservation_price=res, preferred_price=pref,
                          deadline=now + timedelta(days=days_left), created_at=now - timedelta(days=days_in),
                          split_order_allowed=split, min_buyer_score=min_score, escalation_threshold=threshold,
                          auto_accept_enabled=auto, secondary_contact_phone=contact)
    db.add(m)
    await db.flush()
    return listing, m


async def offer(db, listing, buyer, price, qty):
    thread, _ = await ns.get_or_create_thread(listing.id, buyer.id, db)
    _, o = await ns.send_offer(thread.id, buyer.id, SendOfferRequest(offered_price_pkr=price,
                                                                      offered_quantity_maund=qty), db)
    await db.refresh(o)
    return thread, o


async def ask(db, thread):
    """The agent's (seller side's) latest offer in the chat."""
    return (await db.execute(select(NegotiationOffer).where(
        NegotiationOffer.thread_id == thread.id, NegotiationOffer.proposer_id == thread.seller_id)
        .order_by(NegotiationOffer.created_at.desc()).limit(1)
        .execution_options(populate_existing=True))).scalars().first()


async def agent_lines(db, thread):
    return [m.text_content for m in (await db.execute(select(NegotiationMessage).where(
        NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True))
        .order_by(NegotiationMessage.created_at))).scalars().all()]


async def notices(db, user, listing, type_=None):
    tids = {str(t) for t in (await db.execute(select(NegotiationThread.id).where(
        NegotiationThread.listing_id == listing.id))).scalars().all()}
    rows = (await db.execute(select(Notification).where(Notification.user_id == user.id)
                             .execution_options(populate_existing=True))).scalars().all()
    return [n for n in rows if ((n.data_json or {}).get("listing_id") == str(listing.id)
                                or (n.data_json or {}).get("thread_id") in tids) and (not type_ or n.type == type_)]


async def status(db, obj):
    await db.refresh(obj)
    return obj.status


async def market(db, crop):
    price, _ = await za._market(db, crop)
    print(f"   today's Punjab mandi median for {crop}: {price}")
    return price


def step(who, what, result):
    print(f"   {who:8} {what:28} -> {result}")


# ── scenarios ──
@live
async def test_full_negotiation_on_real_wheat_prices(db):
    """A trusted buyer haggles over wheat at today's real mandi price and finally takes the agent's counter."""
    mkt = await market(db, "Wheat")
    assert mkt, "no wheat price in the live DB"
    farmer, (b1, *_) = await people(db)
    res, pref = round(.9 * mkt), round(1.05 * mkt)
    listing, m = await agent_listing(db, farmer, crop="Wheat", res=res, pref=pref)
    print(f"   mandate: lowest {res}, target {pref}, day 5 of 10, 100 maund")

    th, o = await offer(db, listing, b1, round(.6 * mkt), 20)
    step("buyer", f"offers {o.offered_price_pkr:g} x 20", o.status)
    assert o.status == "rejected"
    lines = await agent_lines(db, th)
    assert "AI" in lines[0] and not any(str(int(res)) in t for t in lines)  # disclosed; floor never shown
    assert await notices(db, b1, listing, "offer_rejected")

    th, o = await offer(db, listing, b1, round(.92 * mkt), 20)
    c1 = await ask(db, th)
    step("buyer", f"offers {o.offered_price_pkr:g} x 20", f"agent counters {c1.offered_price_pkr:g}")
    assert res <= c1.offered_price_pkr <= pref and c1.offered_price_pkr >= o.offered_price_pkr

    th, o = await offer(db, listing, b1, round(.92 * mkt), 20)
    c2 = await ask(db, th)
    step("buyer", "offers the same again", f"agent holds at {c2.offered_price_pkr:g}")
    assert c2.offered_price_pkr == c1.offered_price_pkr  # no concession for no concession

    th, o = await offer(db, listing, b1, round(.95 * mkt), 20)
    c3 = await ask(db, th)
    step("buyer", f"raises to {o.offered_price_pkr:g}", f"agent counters {c3.offered_price_pkr:g}")
    assert o.offered_price_pkr <= c3.offered_price_pkr <= c1.offered_price_pkr

    await ns.accept_offer(c3.id, b1.id, db)
    deal = (await db.execute(select(Deal).where(Deal.thread_id == th.id))).scalars().one()
    step("buyer", "accepts the counter", f"deal {deal.agreed_price:g} x {deal.agreed_quantity:g}")
    assert (deal.agreed_price, deal.agreed_quantity, deal.payment_method) == (c3.offered_price_pkr, 20, "jazzcash")
    assert (await db.get(Listing, listing.id)).quantity_available_maund == 80 and await status(db, th) == "deal_made"
    assert await notices(db, b1, listing, "deal_confirmed") and await notices(db, farmer, listing, "deal_confirmed")
    assert not await notices(db, farmer, listing, "agent_escalation")  # the farmer was never woken

    log = await za.agent_log(db, listing.id, farmer.id, lang="skr")
    assert [r["at"] for r in log] == sorted(r["at"] for r in log) and all(r["summary"] for r in log)
    print(f"   audit log: {len(log)} rows, e.g. {log[1]['summary']!r}")


@live
async def test_stale_mandate_is_not_sold_below_todays_market(db):
    """Live data: wheat mandates set in October ask 3920-4360; today's median is far higher."""
    mkt = await market(db, "Wheat")
    farmer, (b1, b2, _) = await people(db)
    if not mkt or .8 * mkt <= 4360:
        pytest.skip("wheat is not far above the October mandates today")
    listing, _ = await agent_listing(db, farmer, crop="Wheat", res=3920, pref=4360)
    th, o = await offer(db, listing, b1, 4360, 20)
    c = await ask(db, th)
    step("buyer", "offers the farmer's target 4360", f"{o.status}, agent asks {c.offered_price_pkr:g}")
    assert o.status == "superseded" and c.offered_price_pkr == math.ceil(.8 * mkt)
    assert any("mandi" in t for t in await agent_lines(db, th))
    await ns.accept_offer(c.id, b1.id, db)
    assert await status(db, th) == "deal_made"

    rice, _ = await agent_listing(db, farmer, crop="Rice", res=3920, pref=4360)  # no mandi match for plain Rice
    _, o = await offer(db, rice, b2, 4360, 20)
    step("buyer", "offers 4360 on Rice", o.status)
    assert o.status == "accepted"


@live
async def test_bidding_war_between_two_buyers_on_potato(db):
    # The numbers below assume no market signal (linear concession: day 5 of 10 asks 2800). With today's live
    # potato forecast the agent concedes sooner or later (4 Dec 2026: -4.7 % -> it asks 2741 and takes B's 2790
    # at once), which is right but not what this scenario tests. Market signals: the wheat tests above.
    with patch.object(za, "_market", no_market):
        await _bidding_war(db)


async def no_market(db, crop):
    return None, None


async def _bidding_war(db):
    farmer, (a, b, _) = await people(db)
    listing, _ = await agent_listing(db, farmer, crop="Potato", category="vegetables", res=2600, pref=3000)
    tha, _ = await offer(db, listing, a, 2700, 50)
    step("A", "offers 2700 x 50", f"agent {(await ask(db, tha)).offered_price_pkr:g}")
    thb, _ = await offer(db, listing, b, 2790, 50)
    step("B", "offers 2790 x 50", f"agent {(await ask(db, thb)).offered_price_pkr:g}")
    _, _ = await offer(db, listing, a, 2795, 50)
    ca = await ask(db, tha)
    step("A", "offers 2795 x 50", f"agent {ca.offered_price_pkr:g}")
    assert ca.offered_price_pkr == 2790 + 28 and any("Another buyer" in t for t in await agent_lines(db, tha))
    thb, ob = await offer(db, listing, b, 2830, 50)
    step("B", "offers 2830 x 50", ob.status)
    assert ob.status == "accepted"
    kinds = [x.message_type for x in (await db.execute(select(NegotiationMessage).where(
        NegotiationMessage.thread_id == thb.id).order_by(NegotiationMessage.created_at))).scalars().all()]
    assert kinds[-2:] == ["offer_accepted", "deal_confirmed"]  # the chat reads in order
    assert (await db.get(Listing, listing.id)).quantity_available_maund == 50 and await status(db, tha) == "active"
    await ns.accept_offer(ca.id, a.id, db)  # A takes the agent's earlier word for the 50 that are left
    step("A", f"accepts {ca.offered_price_pkr:g}", await status(db, tha))
    assert await status(db, tha) == "deal_made" and await status(db, listing) == "sold"


@live
async def test_full_lot_sold_closes_every_other_chat(db):
    farmer, (a, b, c) = await people(db)
    listing, _ = await agent_listing(db, farmer, split=False)
    tha, _ = await offer(db, listing, a, 2800, 100)
    ca = await ask(db, tha)
    thb, _ = await offer(db, listing, b, 2700, 100)
    _, oc = await offer(db, listing, c, 3000, 100)
    step("C", "offers 3000 x 100", oc.status)
    assert oc.status == "accepted" and await status(db, listing) == "sold"
    for th, buyer in ((tha, a), (thb, b)):
        assert await status(db, th) == "closed_by_seller" and await notices(db, buyer, listing, "listing_sold_out")
    assert await status(db, ca) == "superseded"
    with pytest.raises(ValueError, match="no longer available"):
        await ns.accept_offer(ca.id, a.id, db)
    with pytest.raises(ValueError, match="closed thread"):
        await ns.send_offer(tha.id, a.id, SendOfferRequest(offered_price_pkr=3100, offered_quantity_maund=100), db)
    step("A", "tries old counter / new offer", "refused: sold out")


@live
async def test_low_trust_buyer_escalation_one_tap_and_second_contact(db):
    farmer, (low, _, helper) = await people(db, farmer_lang="skr")
    low.reliability_score = 2.0
    listing, _ = await agent_listing(db, farmer, contact=helper.phone_number)
    for price in (2600, 2900):
        th, _ = await offer(db, listing, low, price, 20)
        step("low", f"offers {price}", f"agent {(await ask(db, th)).offered_price_pkr:g}")
        assert (await ask(db, th)).offered_price_pkr == 3000  # no concession to a low-trust buyer
    th, o = await offer(db, listing, low, 3000, 20)
    (esc,) = await notices(db, farmer, listing, "agent_escalation")
    step("low", "offers 3000", f"{o.status}, farmer alerted: {esc.body!r}")
    assert o.status == "pending" and esc.data_json["offer_id"] == str(o.id)
    assert esc.data_json["actions"] == "accept,reject,counter" and esc.data_json["lang"] == "skr"
    assert esc.title == tx.T["esc_title"]["skr"] and esc.data_json["voice_text"] == esc.body

    _, o2 = await offer(db, listing, low, 3050, 20)  # inside the 10-minute pause
    step("low", "offers 3050 within 10 min", "agent waits for the farmer")
    assert o2.status == "pending" and "deciding" in (await agent_lines(db, th))[-1]
    assert await notices(db, farmer, listing, "offer_received")

    await db.execute(update(Notification).where(Notification.id == esc.id)
                     .values(created_at=Notification.created_at - timedelta(minutes=11)))
    out = await za.sweep(db)
    fwd = await notices(db, helper, listing, "agent_escalation_forwarded")
    step("cron", "11 min later, no answer", f"forwarded to the second contact: {len(fwd)}")
    assert out["alerts_forwarded"] >= 1 and len(fwd) == 1 and fwd[0].data_json["farmer_phone"] == farmer.phone_number
    await za.sweep(db)
    assert len(await notices(db, helper, listing, "agent_escalation_forwarded")) == 1  # only once

    await ns.accept_offer(o2.id, farmer.id, db)  # one tap from the push
    assert await notices(db, low, listing, "offer_accepted")
    deal = await ns.confirm_deal(th.id, farmer.id, ConfirmDealRequest(
        pickup_address="Farm gate", payment_method="cash", farmer_phone_for_coordination=farmer.phone_number), db)
    step("farmer", "accepts + confirms", f"deal {deal.agreed_price:g}")
    assert deal.agreed_price == 3050


@live
async def test_alert_price_informs_the_farmer_without_stalling_the_agent(db):
    farmer, (b, *_) = await people(db)
    listing, _ = await agent_listing(db, farmer, threshold=2700)
    th, _ = await offer(db, listing, b, 2750, 20)
    (alert,) = await notices(db, farmer, listing, "agent_escalation")
    assert "offer_id" not in alert.data_json  # nothing for the farmer to accept: the agent countered
    first = await ask(db, th)
    th, _ = await offer(db, listing, b, 2760, 20)  # straight away
    second = await ask(db, th)
    step("buyer", "offers 2750 then 2760", f"agent {first.offered_price_pkr:g} then {second.offered_price_pkr:g}")
    assert second.id != first.id and not any("deciding" in t for t in await agent_lines(db, th))


@live
async def test_deadline_warning_once_then_expiry(db):
    farmer, (a, b, c) = await people(db, farmer_lang="en")
    listing, m = await agent_listing(db, farmer, days_in=9, days_left=1)
    tha, _ = await offer(db, listing, a, 2520, 20)  # day 9 of 10 the agent asks ~2595, so these get counters
    thb, _ = await offer(db, listing, b, 2530, 20)
    warns = [n for n in await notices(db, farmer, listing, "agent_escalation") if n.data_json["reason"] == "deadline_near"]
    step("agent", "deadline in 24 h", f"{len(warns)} warning: {warns[0].body!r}")
    assert len(warns) == 1 and "2520" in warns[0].body  # sent on the first buyer offer, not again on the second
    assert await status(db, tha) == await status(db, thb) == "active"
    assert (await za.sweep(db))["deadline_warnings"] == 0  # already warned

    m.deadline = za.utcnow() - timedelta(minutes=1)
    await db.flush()
    _, o = await offer(db, listing, a, 2700, 20)
    step("A", "offers after the deadline", await status(db, listing))
    assert await status(db, listing) == "expired" and o.status == "superseded"
    assert await status(db, tha) == await status(db, thb) == "closed_by_seller"
    (summary,) = await notices(db, farmer, listing, "agent_expired")
    assert "2 open chat(s)" in summary.body and "2700" in summary.body and summary.data_json["voice_text"]
    assert await notices(db, b, listing, "listing_expired")
    assert (await za.sweep(db))["listings_expired"] == 0
    with pytest.raises(ValueError, match="no longer accepting"):
        await ns.get_or_create_thread(listing.id, c.id, db)


@live
async def test_accepting_a_counter_after_the_deadline_needs_the_farmer(db):
    farmer, (a, *_) = await people(db)
    listing, m = await agent_listing(db, farmer)
    th, _ = await offer(db, listing, a, 2600, 20)
    c = await ask(db, th)
    m.deadline = za.utcnow() - timedelta(minutes=5)  # the daily cron has not run yet
    await db.flush()
    await ns.accept_offer(c.id, a.id, db)
    step("buyer", "accepts after the deadline", await status(db, th))
    assert await status(db, th) == "active" and await notices(db, farmer, listing, "offer_accepted")
    assert not (await db.execute(select(Deal).where(Deal.thread_id == th.id))).scalars().first()


@live
async def test_two_buyers_accept_the_same_lot(db):
    farmer, (a, b, _) = await people(db)
    listing, _ = await agent_listing(db, farmer, split=False)
    tha, _ = await offer(db, listing, a, 2600, 100)
    thb, _ = await offer(db, listing, b, 2600, 100)
    ca, cb = await ask(db, tha), await ask(db, thb)
    await ns.accept_offer(ca.id, a.id, db)
    with pytest.raises(ValueError, match="no longer available"):  # B a moment later
        await ns.accept_offer(cb.id, b.id, db)
    # B at the very same moment: B's request still saw its counter pending and its chat open ...
    thb_obj = await db.get(NegotiationThread, thb.id)
    for listing_status in ("sold", "active"):  # ... and the listing sold, or even still active (row lock decides)
        cb.status, thb_obj.status, listing.status = "pending", "active", listing_status
        await db.flush()
        sp = await db.begin_nested()
        with pytest.raises(ValueError, match="another buyer just bought"):
            await ns.accept_offer(cb.id, b.id, db)
        await sp.rollback()  # what get_db does for the failed request
    deals = (await db.execute(select(func.count()).select_from(Deal).where(Deal.listing_id == listing.id))).scalar()
    step("A + B", "accept the same 100 maund", f"{deals} deal, B gets 409")
    assert deals == 1


@live
async def test_leftover_too_small_and_max_rounds(db):
    farmer, (a, b, _) = await people(db)
    listing, _ = await agent_listing(db, farmer)
    th, _ = await offer(db, listing, a, 3000, 95)
    c = await ask(db, th)
    step("A", "offers 3000 x 95 (lot 10)", f"agent asks for {c.offered_quantity_maund:g}")
    assert c.offered_quantity_maund == 100 and any("too little" in t for t in await agent_lines(db, th))

    thb = None
    for i in range(za.MAX_COUNTERS + 1):
        thb, o = await offer(db, listing, b, 2600 + 10 * i, 20)
    esc = await notices(db, farmer, listing, "agent_escalation")
    step("B", f"{za.MAX_COUNTERS + 1} small raises", f"{o.status}, farmer asked ({esc[-1].data_json['reason']})")
    assert o.status == "pending" and esc[-1].data_json["reason"] == "max_rounds"
    assert esc[-1].data_json["offer_id"] == str(o.id)


@live
async def test_listing_not_in_agent_mode_goes_to_the_farmer(db):
    farmer, (a, *_) = await people(db)
    listing, _ = await agent_listing(db, farmer)
    listing.agent_auto_negotiate = False
    await db.flush()
    th, o = await offer(db, listing, a, 3000, 20)
    assert o.status == "pending" and not await agent_lines(db, th)
    assert await notices(db, farmer, listing, "offer_received")

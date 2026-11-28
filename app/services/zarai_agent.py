# Module 12 ZaraiAgent: answers buyer offers in the negotiation chat for farmers whose listing is in
# agent mode (listing.agent_auto_negotiate + a mandate). It never goes below the reservation price.
#
#   decide()            pure: offer + mandate + time + trust -> reject / counter / accept / escalate / pass
#   handle_buyer_offer  called by negotiation_service.send_offer before its commit
#   on_offer_accepted   called by negotiation_service.accept_offer when the buyer accepts the agent's counter
#   agent_log           FR12.9 timeline for the farmer
import logging
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.negotiation_thread import NegotiationThread
from app.models.user import User
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.services.notification_service import notify

log = logging.getLogger("zarai_agent")

# Boulware (beta < 1) holds the price until late; Conceder (beta > 1) concedes early. Perishables concede early.
BETA = {"fruits": 2.0, "vegetables": 2.0, "grains": 0.5, "pulses": 0.5}
DEFAULT_BETA = 1.0          # linear for anything else (e.g. livestock)
MAX_COUNTERS = 5            # per thread; then the farmer decides
DEADLINE_WARNING = timedelta(hours=24)
PAYMENT_METHODS = ("cash", "bank_transfer", "jazzcash", "easypaisa")
PREFIX = "ZaraiAgent (AI):"


@dataclass
class Decision:
    action: str                   # reject | counter | accept | escalate | pass
    price: Optional[float] = None
    quantity: Optional[float] = None
    reason: str = ""
    alert_farmer: bool = False    # FR12.4: also send the farmer an escalation notice


def _naive_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def target_price(preferred: float, reservation: float, t: float, beta: float) -> float:
    """Time-dependent concession: preferred at t=0, reservation at t=1, never outside [reservation, preferred]."""
    t = min(max(t, 0.0), 1.0)
    return reservation + (preferred - reservation) * (1.0 - t ** (1.0 / beta))


def decide(offer_price: float, offer_qty: float, available_qty: float, mandate, category: Optional[str],
           buyer_score: float, now: datetime, agent_counters: int) -> Decision:
    start, deadline = _naive_utc(mandate.created_at), _naive_utc(mandate.deadline)
    if now >= deadline:
        return Decision("pass", reason="deadline_passed")
    trusted = buyer_score >= mandate.min_buyer_score
    span = (deadline - start).total_seconds()
    t = (now - start).total_seconds() / span if trusted and span > 0 else 0.0  # FR12/FE-8: no concession for low trust
    target = target_price(mandate.preferred_price, mandate.reservation_price, t,
                          BETA.get((category or "").lower(), DEFAULT_BETA))
    near_deadline = deadline - now <= DEADLINE_WARNING
    good_offer = mandate.escalation_threshold is not None and offer_price >= mandate.escalation_threshold

    if offer_price < mandate.reservation_price:
        return Decision("reject", reason="below_floor", alert_farmer=near_deadline)
    qty = available_qty if (not mandate.split_order_allowed and offer_qty < available_qty) else offer_qty
    if offer_price >= target and qty == offer_qty:
        if trusted and mandate.auto_accept_enabled:
            return Decision("accept", offer_price, offer_qty, reason="meets_target")
        return Decision("escalate", reason="low_trust" if not trusted else "auto_accept_off", alert_farmer=True)
    if agent_counters >= MAX_COUNTERS:
        return Decision("escalate", reason="max_rounds", alert_farmer=True)
    price = float(math.ceil(max(target, offer_price, mandate.reservation_price)))
    return Decision("counter", price, qty, reason="split_not_allowed" if qty != offer_qty else "below_target",
                    alert_farmer=good_offer or near_deadline)


def _say(en: str, ur: str) -> str:
    return f"{PREFIX} {ur}\n{en}"


async def _mandate(db: AsyncSession, listing: Listing) -> Optional[ZaraiAgentMandate]:
    if not listing.agent_auto_negotiate:
        return None
    return (await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing.id))).scalars().first()


def _agent_msg(db, thread, text_, type_="text", offer_id=None):
    db.add(NegotiationMessage(thread_id=thread.id, sender_id=thread.seller_id, message_type=type_,
                              text_content=text_, offer_id=offer_id, by_agent=True))


def _alert_farmer(db, thread, offer_price, qty, reason):
    why = {"low_trust": "the buyer's reliability score is below your minimum",
           "auto_accept_off": "auto-accept is off for this listing",
           "max_rounds": "the buyer and the agent could not agree after several rounds",
           "below_target": "this offer reached your alert price", "split_not_allowed": "this offer reached your alert price",
           "below_floor": "your deadline is close and the offers are still below your minimum"}.get(reason, reason)
    notify(db, thread.seller_id, "agent_escalation", "ZaraiAgent needs your decision",
           f"Offer Rs. {offer_price}/maund for {qty} maund: {why}. Open the chat to accept, reject or counter.",
           {"thread_id": thread.id, "listing_id": thread.listing_id, "reason": reason})


async def _deal_defaults(db: AsyncSession, listing: Listing, thread: NegotiationThread) -> dict:
    farmer = await db.get(User, thread.seller_id)
    methods = [m for m in (listing.payment_methods_accepted or []) if m in PAYMENT_METHODS]
    return {"pickup_address": listing.pickup_location or "To be agreed in the chat",
            "payment_method": methods[0] if methods else "cash",
            "farmer_phone_for_coordination": (farmer.phone_number if farmer else None) or "",
            "special_instructions": "Deal closed by ZaraiAgent for the farmer."}


async def _close(db, thread, listing, offer) -> None:
    from app.services.negotiation_service import create_deal_from_offer  # avoid an import cycle
    await create_deal_from_offer(db, thread, offer, by_agent=True, **await _deal_defaults(db, listing, thread))


async def handle_buyer_offer(db: AsyncSession, thread: NegotiationThread, listing: Listing,
                             offer: NegotiationOffer) -> bool:
    """Return True when the agent dealt with the offer (send_offer then skips the farmer's 'new offer' notice)."""
    mandate = await _mandate(db, listing)
    if mandate is None:
        return False
    buyer = await db.get(User, thread.buyer_id)
    pending_push = db.info.setdefault("pending_push", [])
    mark = len(pending_push)
    try:
        async with db.begin_nested():  # an agent failure rolls back only its own changes; the buyer's offer stays
            prior = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True)))).scalar()
            counters = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True),
                NegotiationMessage.message_type == "offer"))).scalar()
            d = decide(offer.offered_price_pkr, offer.offered_quantity_maund, listing.quantity_available_maund,
                       mandate, listing.category, buyer.reliability_score if buyer else 0.0,
                       datetime.now(timezone.utc).replace(tzinfo=None), counters)
            if d.action == "pass":
                return False
            if not prior:  # FR12.6: buyers are told they are talking to an AI delegate
                _agent_msg(db, thread, _say("I am ZaraiAgent, an AI assistant negotiating for the farmer.",
                                            "میں زرعی ایجنٹ ہوں، کسان کی طرف سے بات کرنے والا اے آئی معاون۔"))
            await _act(db, thread, listing, offer, d)
    except Exception:
        log.exception("ZaraiAgent failed on offer %s; left for the farmer", offer.id)
        del pending_push[mark:]
        return False
    return True


async def _act(db, thread, listing, offer, d: Decision) -> None:
    p, q = offer.offered_price_pkr, offer.offered_quantity_maund
    if d.action == "reject":
        offer.status = "rejected"
        _agent_msg(db, thread, _say("This price is below what the farmer can accept. Please send a higher offer.",
                                    "یہ قیمت کسان کی قابلِ قبول قیمت سے کم ہے۔ براہ کرم زیادہ قیمت کی پیشکش بھیجیں۔"),
                   "offer_rejected", offer.id)
        notify(db, thread.buyer_id, "offer_rejected", "Your offer was declined",
               "ZaraiAgent: the price is too low. You can send a new offer.", {"thread_id": thread.id, "offer_id": offer.id})
    elif d.action == "counter":
        offer.status = "superseded"  # same as a human counter: one pending offer per thread
        counter = NegotiationOffer(thread_id=thread.id, proposer_id=thread.seller_id, offered_price_pkr=d.price,
                                   offered_quantity_maund=d.quantity, status="pending")
        db.add(counter)
        await db.flush()
        _agent_msg(db, thread, f"Counter offer: Rs. {d.price}/maund for {d.quantity} maund", "offer", counter.id)
        note = ("The farmer sells the full quantity only. " if d.reason == "split_not_allowed" else "")
        _agent_msg(db, thread, _say(f"{note}I can do Rs. {d.price:g} per maund for {d.quantity:g} maund.",
                                    ("کسان صرف پوری مقدار بیچتے ہیں۔ " if note else "")
                                    + f"میں {d.price:g} روپے فی من، {d.quantity:g} من پر سودا کر سکتا ہوں۔"))
        notify(db, thread.buyer_id, "offer_received", "Counter offer",
               f"ZaraiAgent: Rs. {d.price}/maund for {d.quantity} maund", {"thread_id": thread.id, "offer_id": counter.id})
    elif d.action == "accept":
        offer.status = "accepted"
        _agent_msg(db, thread, _say("Offer accepted! The deal is confirmed.", "پیشکش منظور! سودا طے ہو گیا۔"),
                   "offer_accepted", offer.id)
        await _close(db, thread, listing, offer)
    elif d.action == "escalate":
        _agent_msg(db, thread, _say("I have passed this offer to the farmer to decide.",
                                    "میں نے یہ پیشکش کسان کو فیصلے کے لیے بھیج دی ہے۔"))
    if d.alert_farmer:
        _alert_farmer(db, thread, p, q, d.reason)


async def on_offer_accepted(db: AsyncSession, thread: NegotiationThread, offer: NegotiationOffer,
                            accepting_user_id: uuid.UUID) -> bool:
    """Buyer accepted a counter the agent made -> close the deal now (FR12.7). True if a deal was made."""
    if accepting_user_id != thread.buyer_id or offer.proposer_id != thread.seller_id:
        return False
    by_agent = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
        NegotiationMessage.offer_id == offer.id, NegotiationMessage.by_agent.is_(True)))).scalar()
    listing = await db.get(Listing, thread.listing_id)
    mandate = await _mandate(db, listing) if by_agent else None
    buyer = await db.get(User, thread.buyer_id)
    if not mandate or not mandate.auto_accept_enabled or (buyer and buyer.reliability_score < mandate.min_buyer_score):
        return False  # the farmer confirms by hand (they already got 'offer_accepted')
    try:
        async with db.begin_nested():
            await _close(db, thread, listing, offer)
    except ValueError:  # e.g. the quantity was sold to someone else meanwhile
        return False
    return True


async def agent_log(db: AsyncSession, listing_id: uuid.UUID, farmer_id: uuid.UUID) -> list[dict]:
    listing = await db.get(Listing, listing_id)
    if not listing:
        raise LookupError("Listing not found")
    if listing.farmer_id != farmer_id:
        raise PermissionError("Forbidden")
    rows = (await db.execute(
        select(NegotiationMessage, NegotiationThread, User, NegotiationOffer)
        .join(NegotiationThread, NegotiationThread.id == NegotiationMessage.thread_id)
        .join(User, User.id == NegotiationThread.buyer_id)
        .outerjoin(NegotiationOffer, NegotiationOffer.id == NegotiationMessage.offer_id)
        .where(NegotiationThread.listing_id == listing_id,
               or_(NegotiationMessage.message_type.in_(("offer", "offer_accepted", "offer_rejected", "deal_confirmed")),
                   NegotiationMessage.by_agent.is_(True)))
        .order_by(NegotiationMessage.created_at, NegotiationMessage.id))).all()
    return [{"at": m.created_at, "thread_id": th.id, "buyer_id": th.buyer_id, "buyer_name": b.full_name,
             "actor": "agent" if m.by_agent else ("farmer" if m.sender_id == th.seller_id else "buyer"),
             "event": m.message_type, "text": m.text_content,
             "price": o.offered_price_pkr if o else None, "quantity": o.offered_quantity_maund if o else None,
             "offer_status": o.status if o else None} for m, th, b, o in rows]

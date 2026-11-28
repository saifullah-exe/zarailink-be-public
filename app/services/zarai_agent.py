# Module 12 ZaraiAgent: negotiates for farmers whose listing is in agent mode (listing.agent_auto_negotiate
# + a mandate), with many buyers at once, inside the normal negotiation chat. Prices come from a
# deterministic engine (no LLM decides a price), and it never goes below the reservation price.
#
#   decide()            pure: one buyer offer + mandate + time + trust + signals -> what to do
#   handle_buyer_offer  called by negotiation_service.send_offer before its commit
#   on_offer_accepted   buyer accepted the agent's counter -> close the deal
#   after_deal          coordinator: other buyers are told about sold-out / smaller quantity
#   expire_listing / expire_due   deadline passed: close every chat, listing -> expired, farmer summary
#   agent_log           FR12.9 / SEC-7 timeline
#
# Strategy references: time-dependent Boulware/Conceder tactics (Faratin et al. 1998); one-to-many
# coordination where the best offer elsewhere becomes each thread's outside option (Nguyen & Jennings,
# AAMAS 2004); "no concession for no concession" from the opponent-modelling literature.
import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.negotiation_thread import NegotiationThread
from app.models.notification import Notification
from app.models.user import User
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.services.notification_service import notify

log = logging.getLogger("zarai_agent")

# Boulware (beta < 1) holds the price until late; Conceder (beta > 1) concedes early. Perishables concede early.
BETA = {"fruits": 2.0, "vegetables": 2.0, "grains": 0.5, "pulses": 0.5}
DEFAULT_BETA = 1.0            # linear for anything else (e.g. livestock)
FORECAST_MOVE_PCT = 3.0       # Module 7 signal threshold (same as price_forecast.SIGNAL_THRESHOLD_PCT)
RISING_BETA, FALLING_BETA = 0.6, 1.6   # beta multipliers: prices rising -> hold, falling -> concede sooner
MARKET_FLOOR_RATIO = 0.7      # FR12.6: bids below 70 % of today's mandi median are rejected without a counter
FALLBACK_FLOOR_RATIO = 0.8    # no market data: below 80 % of the reservation price
MAX_COUNTERS = 5              # per thread; then the farmer decides
DEADLINE_WARNING = timedelta(hours=24)
ESCALATION_PAUSE = timedelta(minutes=10)  # SDS: wait this long for the farmer, then resume
PAYMENT_METHODS = ("cash", "bank_transfer", "jazzcash", "easypaisa")
PREFIX = "ZaraiAgent (AI):"


@dataclass
class Signals:
    competing: Optional[float] = None            # best standing offer from another trusted buyer (outside option)
    market_price: Optional[float] = None         # Punjab mandi median, Rs/maund (Module 6)
    forecast_change_pct: Optional[float] = None  # predicted 7-day move, % (Module 7)
    buyer_raise: Optional[float] = None          # this buyer's change since their previous offer
    last_counter: Optional[float] = None         # the agent's previous counter in this thread


@dataclass
class Decision:
    action: str                   # reject | counter | accept | escalate | expire
    price: Optional[float] = None
    quantity: Optional[float] = None
    reason: str = ""
    alert_farmer: bool = False    # FR12.4: also send the farmer an escalation notice
    notes: list = field(default_factory=list)


def _naive_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def target_price(preferred: float, reservation: float, t: float, beta: float) -> float:
    """Time-dependent concession: preferred at t=0, reservation at t=1, never outside [reservation, preferred]."""
    t = min(max(t, 0.0), 1.0)
    return reservation + (preferred - reservation) * (1.0 - t ** (1.0 / beta))


def beta_for(category: Optional[str], forecast_change_pct: Optional[float]) -> float:
    b = BETA.get((category or "").lower(), DEFAULT_BETA)
    if forecast_change_pct is not None and forecast_change_pct >= FORECAST_MOVE_PCT:
        b *= RISING_BETA
    elif forecast_change_pct is not None and forecast_change_pct <= -FORECAST_MOVE_PCT:
        b *= FALLING_BETA
    return b


def reject_floor(reservation: float, market_price: Optional[float]) -> float:
    market = MARKET_FLOOR_RATIO * market_price if market_price else FALLBACK_FLOOR_RATIO * reservation
    return min(reservation, market)


def outbid_step(price: float) -> float:
    return max(round(price * 0.01), 10.0)


def decide(offer_price: float, offer_qty: float, available_qty: float, mandate, category: Optional[str],
           buyer_score: float, now: datetime, agent_counters: int, s: Optional[Signals] = None) -> Decision:
    s = s or Signals()
    start, deadline = _naive_utc(mandate.created_at), _naive_utc(mandate.deadline)
    if now >= deadline:
        return Decision("expire", reason="deadline_passed")
    res, pref = mandate.reservation_price, mandate.preferred_price
    trusted = buyer_score >= mandate.min_buyer_score
    span = (deadline - start).total_seconds()
    t = (now - start).total_seconds() / span if trusted and span > 0 else 0.0  # FE-8: no concession for low trust
    near_deadline = deadline - now <= DEADLINE_WARNING
    target, notes = target_price(pref, res, t, beta_for(category, s.forecast_change_pct)), []

    if s.competing is not None and s.competing >= res and s.competing + outbid_step(s.competing) > target:
        target = s.competing + outbid_step(s.competing)       # beat the best other buyer, or no deal
        notes.append("competing_offer")
    if s.last_counter and s.buyer_raise is not None and s.buyer_raise <= 0 and not near_deadline \
            and s.last_counter > target:
        target = s.last_counter                                # no concession for no concession
        notes.append("no_concession")
    good_offer = mandate.escalation_threshold is not None and offer_price >= mandate.escalation_threshold

    if offer_price < reject_floor(res, s.market_price):
        return Decision("reject", reason="below_floor", alert_farmer=near_deadline, notes=notes)
    qty = available_qty if (not mandate.split_order_allowed and offer_qty < available_qty) else offer_qty
    if offer_price >= target and offer_price >= res and qty == offer_qty:
        if trusted and mandate.auto_accept_enabled:
            return Decision("accept", offer_price, offer_qty, reason="best_offer", notes=notes)
        return Decision("escalate", reason="low_trust" if not trusted else "auto_accept_off", alert_farmer=True,
                        notes=notes)
    if agent_counters >= MAX_COUNTERS:
        return Decision("escalate", reason="max_rounds", alert_farmer=True, notes=notes)
    price = float(math.ceil(max(target, offer_price, res)))
    reason = "split_not_allowed" if qty != offer_qty else (notes[0] if notes else "below_target")
    return Decision("counter", price, qty, reason=reason, alert_farmer=good_offer or near_deadline, notes=notes)


# ─────────────────────────── chat side effects ───────────────────────────

def _say(en: str, ur: str) -> str:
    return f"{PREFIX} {ur}\n{en}"


def _agent_msg(db, thread, text_, type_="text", offer_id=None):
    db.add(NegotiationMessage(thread_id=thread.id, sender_id=thread.seller_id, message_type=type_,
                              text_content=text_, offer_id=offer_id, by_agent=True))


async def _mandate(db: AsyncSession, listing: Listing) -> Optional[ZaraiAgentMandate]:
    if not listing.agent_auto_negotiate:
        return None
    return (await db.execute(select(ZaraiAgentMandate).where(ZaraiAgentMandate.listing_id == listing.id))).scalars().first()


def _alert_farmer(db, thread, offer_price, qty, reason):
    why = {"low_trust": "the buyer's reliability score is below your minimum",
           "auto_accept_off": "auto-accept is off for this listing",
           "max_rounds": "the buyer and the agent could not agree after several rounds",
           "below_floor": "your deadline is close and the offers are still too low"}.get(reason, "this offer reached your alert price or your deadline is close")
    notify(db, thread.seller_id, "agent_escalation", "ZaraiAgent needs your decision",
           f"Offer Rs. {offer_price}/maund for {qty} maund: {why}. Open the chat to accept, reject or counter.",
           {"thread_id": thread.id, "listing_id": thread.listing_id, "reason": reason})


async def _paused(db: AsyncSession, thread: NegotiationThread, now: datetime) -> bool:
    """After an escalation the agent waits ESCALATION_PAUSE for the farmer, unless the farmer already answered."""
    since = now - ESCALATION_PAUSE
    esc = (await db.execute(select(func.max(Notification.created_at)).where(
        Notification.user_id == thread.seller_id, Notification.type == "agent_escalation",
        Notification.data_json["thread_id"].astext == str(thread.id), Notification.created_at >= since))).scalar()
    if not esc:
        return False
    answered = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
        NegotiationMessage.thread_id == thread.id, NegotiationMessage.sender_id == thread.seller_id,
        NegotiationMessage.by_agent.is_(False), NegotiationMessage.created_at >= esc))).scalar()
    return not answered


async def _signals(db: AsyncSession, thread: NegotiationThread, listing: Listing, mandate, offer) -> Signals:
    s = Signals()
    # outside option: best offer of another trusted buyer still negotiating, for a quantity we can still sell
    s.competing = (await db.execute(
        select(func.max(NegotiationOffer.offered_price_pkr))
        .join(NegotiationThread, NegotiationThread.id == NegotiationOffer.thread_id)
        .join(User, User.id == NegotiationThread.buyer_id)
        .where(NegotiationThread.listing_id == listing.id, NegotiationThread.status == "active",
               NegotiationThread.id != thread.id, NegotiationOffer.proposer_id == NegotiationThread.buyer_id,
               NegotiationOffer.status.in_(("pending", "superseded")),
               NegotiationOffer.offered_quantity_maund <= listing.quantity_available_maund,
               User.reliability_score >= mandate.min_buyer_score))).scalar()
    # ponytail: a buyer's best-ever offer in an open thread counts as their standing bid
    history = (await db.execute(select(NegotiationOffer).where(
        NegotiationOffer.thread_id == thread.id, NegotiationOffer.id != offer.id)
        .order_by(NegotiationOffer.created_at.desc()))).scalars().all()
    prev_buyer = next((o for o in history if o.proposer_id == thread.buyer_id), None)
    last_agent = next((o for o in history if o.proposer_id == thread.seller_id), None)
    s.buyer_raise = offer.offered_price_pkr - prev_buyer.offered_price_pkr if prev_buyer else None
    s.last_counter = last_agent.offered_price_pkr if last_agent else None
    s.market_price, s.forecast_change_pct = await _market(db, listing.crop_type)
    return s


async def _market(db: AsyncSession, crop_type: str) -> tuple[Optional[float], Optional[float]]:
    """Today's Punjab median and the 7-day forecast move (Modules 6/7). Missing data -> (None, None)."""
    try:
        from app.services import market_insights_service as mi, price_forecast as pf
        fc = await mi.price_forecast(db, crop_type)
        cur, week = fc.get("current_price"), (fc.get("next_week") or {}).get("mean")
        return cur, (pf.change_pct(cur, week) if cur and week else None)
    except Exception:  # unknown crop, no forecast yet, Redis down: negotiate without market signals
        return None, None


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


# ─────────────────────────── entry points ───────────────────────────

async def handle_buyer_offer(db: AsyncSession, thread: NegotiationThread, listing: Listing,
                             offer: NegotiationOffer) -> bool:
    """Return True when the agent dealt with the offer (send_offer then skips the farmer's 'new offer' notice)."""
    mandate = await _mandate(db, listing)
    if mandate is None:
        return False
    pending_push = db.info.setdefault("pending_push", [])
    mark = len(pending_push)
    try:
        async with db.begin_nested():  # an agent failure rolls back only its own changes; the buyer's offer stays
            now = utcnow()
            if now < _naive_utc(mandate.deadline) and await _paused(db, thread, now):
                return False  # waiting for the farmer's answer to an escalation
            buyer = await db.get(User, thread.buyer_id)
            prior = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True)))).scalar()
            counters = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True),
                NegotiationMessage.message_type == "offer"))).scalar()
            d = decide(offer.offered_price_pkr, offer.offered_quantity_maund, listing.quantity_available_maund,
                       mandate, listing.category, buyer.reliability_score if buyer else 0.0, now, counters,
                       await _signals(db, thread, listing, mandate, offer))
            if d.action == "expire":
                await expire_listing(db, listing)
                return True
            if not prior:  # FR12.6: buyers are told they are talking to an AI delegate
                _agent_msg(db, thread, _say("I am ZaraiAgent, an AI assistant negotiating for the farmer.",
                                            "میں زرعی ایجنٹ ہوں، کسان کی طرف سے بات کرنے والا اے آئی معاون۔"))
            await _act(db, thread, listing, offer, d)
    except Exception:
        log.exception("ZaraiAgent failed on offer %s; left for the farmer", offer.id)
        del pending_push[mark:]
        await _reload(db, offer, thread, listing)  # the savepoint rollback expired what the agent touched
        return False
    return True


async def _reload(db, *objs) -> None:
    for o in objs:
        try:
            await db.refresh(o)
        except Exception:  # never let the clean-up hide the original failure
            log.exception("ZaraiAgent could not reload %r", o)


async def _act(db, thread, listing, offer, d: Decision) -> None:
    p, q = offer.offered_price_pkr, offer.offered_quantity_maund
    if d.action == "reject":
        offer.status = "rejected"
        _agent_msg(db, thread, _say("This price is far below what the farmer can accept. Please send a higher offer.",
                                    "یہ قیمت کسان کی قابلِ قبول قیمت سے بہت کم ہے۔ براہ کرم زیادہ قیمت کی پیشکش بھیجیں۔"),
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
        en, ur = [], []
        if "competing_offer" in d.notes:
            en.append("Another buyer has offered more for this crop."); ur.append("ایک اور خریدار نے اس فصل کی زیادہ قیمت لگائی ہے۔")
        if d.reason == "split_not_allowed":
            en.append("The farmer sells the full quantity only."); ur.append("کسان صرف پوری مقدار بیچتے ہیں۔")
        en.append(f"I can do Rs. {d.price:g} per maund for {d.quantity:g} maund.")
        ur.append(f"میں {d.price:g} روپے فی من، {d.quantity:g} من پر سودا کر سکتا ہوں۔")
        _agent_msg(db, thread, _say(" ".join(en), " ".join(ur)))
        notify(db, thread.buyer_id, "offer_received", "Counter offer",
               f"ZaraiAgent: Rs. {d.price}/maund for {d.quantity} maund", {"thread_id": thread.id, "offer_id": counter.id})
    elif d.action == "accept":
        try:
            async with db.begin_nested():  # lost a race for the quantity -> tell this buyer, don't fail the request
                await _close(db, thread, listing, offer)
        except ValueError:
            left = (await db.execute(select(Listing.quantity_available_maund).where(Listing.id == listing.id))).scalar()
            offer.status = "rejected"
            _agent_msg(db, thread, _say(f"Sorry, another buyer just bought it. {left:g} maund left.",
                                        f"معذرت، ابھی ایک اور خریدار نے یہ مقدار خرید لی۔ {left:g} من باقی ہے۔"),
                       "offer_rejected", offer.id)
            notify(db, thread.buyer_id, "offer_rejected", "Quantity no longer available",
                   "ZaraiAgent: another buyer was faster. You can make a new offer for what is left.",
                   {"thread_id": thread.id, "offer_id": offer.id})
            return
        offer.status = "accepted"
        _agent_msg(db, thread, _say("Offer accepted! The deal is confirmed.", "پیشکش منظور! سودا طے ہو گیا۔"),
                   "offer_accepted", offer.id)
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
        await _reload(db, thread, listing)
        return False
    return True


async def _open_threads(db: AsyncSession, listing_id: uuid.UUID, exclude: Optional[uuid.UUID] = None):
    q = select(NegotiationThread).where(NegotiationThread.listing_id == listing_id, NegotiationThread.status == "active")
    if exclude:
        q = q.where(NegotiationThread.id != exclude)
    return (await db.execute(q)).scalars().all()


async def _pending(db: AsyncSession, thread_id: uuid.UUID):
    return (await db.execute(select(NegotiationOffer).where(
        NegotiationOffer.thread_id == thread_id, NegotiationOffer.status == "pending"))).scalars().all()


async def after_deal(db: AsyncSession, listing: Listing, closed_thread_id: uuid.UUID) -> None:
    """Coordinator step after any deal on an agent listing: the other buyers learn what is left (FE-3)."""
    if not listing.agent_auto_negotiate:
        return
    left = listing.quantity_available_maund
    for th in await _open_threads(db, listing.id, exclude=closed_thread_id):
        pend = await _pending(db, th.id)
        if listing.status == "sold":
            for o in pend:
                o.status = "superseded"
            th.status = "closed_by_seller"
            _agent_msg(db, th, _say("Sorry, this crop has been sold to another buyer.",
                                    "معذرت، یہ فصل کسی اور خریدار کو بیچ دی گئی ہے۔"), "thread_closed")
            notify(db, th.buyer_id, "listing_sold_out", "Sold out",
                   "ZaraiAgent: this crop has been sold to another buyer.", {"thread_id": th.id, "listing_id": listing.id})
        elif any(o.offered_quantity_maund > left for o in pend):
            for o in pend:
                o.status = "superseded"
            _agent_msg(db, th, _say(f"Part of this crop was just sold. {left:g} maund left: please send a new offer.",
                                    f"اس فصل کا کچھ حصہ ابھی بک گیا۔ {left:g} من باقی ہے، براہ کرم نئی پیشکش بھیجیں۔"))
            notify(db, th.buyer_id, "listing_quantity_changed", "Less quantity left",
                   f"ZaraiAgent: {left:g} maund left. Send a new offer.", {"thread_id": th.id, "listing_id": listing.id})


async def expire_listing(db: AsyncSession, listing: Listing) -> int:
    """SDS 'Negotiation Deadline Expired': close every open chat, listing -> expired, farmer gets a summary."""
    threads = await _open_threads(db, listing.id)
    best = (await db.execute(
        select(func.max(NegotiationOffer.offered_price_pkr))
        .join(NegotiationThread, NegotiationThread.id == NegotiationOffer.thread_id)
        .where(NegotiationThread.listing_id == listing.id,
               NegotiationOffer.proposer_id == NegotiationThread.buyer_id))).scalar()
    for th in threads:
        for o in await _pending(db, th.id):
            o.status = "superseded"
        th.status = "closed_by_seller"
        _agent_msg(db, th, _say("The farmer's selling deadline has passed, so this negotiation is closed.",
                                "کسان کی فروخت کی آخری تاریخ گزر گئی، اس لیے یہ بات چیت بند کر دی گئی ہے۔"), "thread_closed")
        notify(db, th.buyer_id, "listing_expired", "Negotiation closed",
               "ZaraiAgent: the farmer's deadline has passed.", {"thread_id": th.id, "listing_id": listing.id})
    listing.status = "expired"
    notify(db, listing.farmer_id, "agent_expired", "ZaraiAgent deadline passed",
           f"No deal before your deadline for {listing.crop_type}. {len(threads)} open chat(s) closed"
           + (f"; best buyer offer was Rs. {best}/maund." if best else "; no buyer offers.")
           + " You can relist with a new mandate.", {"listing_id": listing.id})
    return len(threads)


async def expire_due(db: AsyncSession, now: Optional[datetime] = None) -> dict:
    """Daily sweep (cron) for agent listings whose deadline passed with nobody writing to them."""
    now = now or utcnow()
    listings = (await db.execute(
        select(Listing).join(ZaraiAgentMandate, ZaraiAgentMandate.listing_id == Listing.id)
        .where(Listing.agent_auto_negotiate.is_(True), Listing.status == "active",
               ZaraiAgentMandate.deadline <= now))).scalars().all()
    closed = 0
    for listing in listings:
        closed += await expire_listing(db, listing)
    return {"listings_expired": len(listings), "threads_closed": closed}


async def agent_log(db: AsyncSession, listing_id: uuid.UUID, user_id: Optional[uuid.UUID], admin: bool = False) -> list[dict]:
    listing = await db.get(Listing, listing_id)
    if not listing:
        raise LookupError("Listing not found")
    if not admin and listing.farmer_id != user_id:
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

# Module 12 ZaraiAgent: negotiates for farmers whose listing is in agent mode (listing.agent_auto_negotiate
# + a mandate), with many buyers at once, inside the normal negotiation chat. Prices come from a
# deterministic engine (no LLM decides a price), and it never goes below the reservation price.
#
#   decide()            pure: one buyer offer + mandate + time + trust + signals -> what to do
#   handle_buyer_offer  called by negotiation_service.send_offer before its commit
#   on_offer_accepted   buyer accepted the agent's counter -> close the deal
#   after_deal          coordinator: other buyers are told about sold-out / smaller quantity
#   expire_listing / expire_due   deadline passed: close every chat, listing -> expired, farmer summary
#   warn_deadlines      FR12.4: < 24 h left and no deal -> farmer alert (daily cron)
#   forward_unanswered  FR12.4: alert unanswered after ESCALATION_PAUSE -> the mandate's second contact
#   agent_log           FR12.9 / SEC-7 timeline, with a `summary` line in the reader's language
# Texts outside the chat are in the reader's language (zarai_agent_text); chat lines stay Urdu + English.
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

from sqlalchemy import String, cast, exists, func, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing
from app.models.negotiation_message import NegotiationMessage
from app.models.negotiation_offer import NegotiationOffer
from app.models.negotiation_thread import NegotiationThread
from app.models.notification import Notification
from app.models.user import User
from app.models.zarai_agent_mandate import ZaraiAgentMandate
from app.services import zarai_agent_text as tx
from app.services.notice_text import en_ur
from app.services.notification_service import notify

log = logging.getLogger("zarai_agent")

# Boulware (beta < 1) holds the price until late; Conceder (beta > 1) concedes early. Perishables concede early.
BETA = {"fruits": 2.0, "vegetables": 2.0, "grains": 0.5, "pulses": 0.5}
DEFAULT_BETA = 1.0            # linear for anything else (e.g. livestock)
# The crop decides first: real listings carry wrong categories (Rice as "vegetables", Cotton as "grains").
CROP_BETA = {**dict.fromkeys(("wheat", "rice", "paddy", "basmati", "maize", "corn", "gram", "masoor", "moong", "mash",
                              "cotton", "canola", "mustard", "barley", "sorghum", "millet"), 0.5),
             **dict.fromkeys(("potato", "onion", "garlic"), 1.0),  # store for weeks
             **dict.fromkeys(("tomato", "mango", "apple", "grapes", "banana", "citrus", "kinnow", "guava", "peach",
                              "sugarcane", "spinach", "cauliflower", "cabbage", "chilli", "okra", "peas"), 2.0)}
FORECAST_MOVE_PCT = 3.0       # Module 7 signal threshold (same as price_forecast.SIGNAL_THRESHOLD_PCT)
RISING_BETA, FALLING_BETA = 0.6, 1.6   # beta multipliers: prices rising -> hold, falling -> concede sooner
MARKET_FLOOR_RATIO = 0.7      # FR12.6: bids below 70 % of today's mandi median are rejected without a counter
FALLBACK_FLOOR_RATIO = 0.8    # no market data: below 80 % of the reservation price
MARKET_SELL_RATIO = 0.8       # never sells on its own below 80 % of today's mandi median, whatever the mandate says
MARKET_MAX_AGE = timedelta(days=7)  # older mandi data is ignored
MAX_COUNTERS = 5              # per thread; then the farmer decides
DEADLINE_WARNING = timedelta(hours=24)   # last day: the agent concedes even if the buyer did not move
WARN_AHEAD = timedelta(hours=36)         # "deadline close" alert; the daily cron so warns 12-36 h ahead
ESCALATION_PAUSE = timedelta(minutes=10)  # SDS: wait this long for the farmer, then resume
PAYMENT_METHODS = ("cash", "bank_transfer", "jazzcash", "easypaisa")
PREFIX = "ZaraiAgent (AI):"
FORWARD_LOOKBACK = timedelta(hours=26)  # the daily cron sees every alert of the last day
ESCALATION_ACTIONS = "accept,reject,counter"  # FR12.5 one-tap buttons on the push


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


def beta_for(category: Optional[str], forecast_change_pct: Optional[float], crop: Optional[str] = None) -> float:
    b = next((CROP_BETA[w] for w in (crop or "").lower().split() if w in CROP_BETA), None) \
        or BETA.get((category or "").lower(), DEFAULT_BETA)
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
           buyer_score: float, now: datetime, agent_counters: int, s: Optional[Signals] = None,
           crop: Optional[str] = None, min_lot: float = 0.0) -> Decision:
    s = s or Signals()
    start, deadline = _naive_utc(mandate.created_at), _naive_utc(mandate.deadline)
    if now >= deadline:
        return Decision("expire", reason="deadline_passed")
    res, pref, notes = mandate.reservation_price, mandate.preferred_price, []
    # Farmer: a mandate set weeks ago can sit far under today's mandi price -> ask at least 80 % of it.
    low = max(res, MARKET_SELL_RATIO * s.market_price) if s.market_price else res
    if low > res:
        notes.append("market_price")
    trusted = buyer_score >= mandate.min_buyer_score
    span = (deadline - start).total_seconds()
    t = (now - start).total_seconds() / span if trusted and span > 0 else 0.0  # FE-8: no concession for low trust
    near_deadline = deadline - now <= DEADLINE_WARNING
    target = target_price(max(pref, low), low, t, beta_for(category, s.forecast_change_pct, crop))

    if s.competing is not None and s.competing >= res and s.competing + outbid_step(s.competing) > target:
        target = s.competing + outbid_step(s.competing)       # beat the best other buyer, or no deal
        notes.append("competing_offer")
    elif s.last_counter:
        # Buyer: the seller side never asks more than its last counter in this chat (monotonic concession), so
        # offering what the agent last asked always closes. Only a better offer from another buyer lifts it.
        if s.buyer_raise is not None and s.buyer_raise <= 0 and not near_deadline and s.last_counter > target:
            notes.append("no_concession")                      # no concession for no concession
        target = s.last_counter if "no_concession" in notes else min(target, s.last_counter)
    good_offer = mandate.escalation_threshold is not None and offer_price >= mandate.escalation_threshold

    if offer_price < reject_floor(res, s.market_price):
        return Decision("reject", reason="below_floor", notes=notes)
    left = available_qty - offer_qty
    qty_reason = "split_not_allowed" if not mandate.split_order_allowed and left > 0 else \
        "leftover_too_small" if 0 < left < min_lot else None  # what's left could never be sold on its own
    qty = available_qty if qty_reason else offer_qty
    floor = max(res, low)
    if s.last_counter and "competing_offer" not in notes:  # the market floor never overrules the seller's own word
        floor = max(res, min(floor, s.last_counter))
    if offer_price >= target and offer_price >= floor and not qty_reason:
        if trusted and mandate.auto_accept_enabled:
            return Decision("accept", offer_price, offer_qty, reason="best_offer", notes=notes)
        return Decision("escalate", reason="low_trust" if not trusted else "auto_accept_off", alert_farmer=True,
                        notes=notes)
    if agent_counters >= MAX_COUNTERS:
        return Decision("escalate", reason="max_rounds", alert_farmer=True, notes=notes)
    # Same quantity: never below the buyer's own offer. Full lot instead: the agent's own price for the full lot
    # (the buyer's per-maund price was for a different, smaller deal).
    price = float(math.ceil(max(target, floor) if qty_reason else max(target, offer_price, floor)))
    reason = qty_reason or (notes[-1] if notes else "below_target")
    return Decision("counter", price, qty, reason=reason, alert_farmer=good_offer, notes=notes)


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


async def _tell(db, user_id, type_: str, key: str, data: dict, voice: bool = False, **kw) -> None:
    """Notice in the reader's language. voice=True (farmer alerts, FR12.4): the push also carries `voice_text`
    + `lang` so the app reads it aloud with the phone's text-to-speech. The push itself shows English + Urdu
    (notify `push`); a kw value may be a function of the language (a translated part such as `why`)."""
    lang = tx.lang_of(await db.get(User, user_id))
    here = {k: v(lang) if callable(v) else v for k, v in kw.items()}
    title, body = tx.t(key + "_title", lang, **here), tx.t(key + "_body", lang, **here)
    notify(db, user_id, type_, title, body, {**data, "voice_text": body, "lang": lang} if voice else data,
           push=en_ur(tx.t, key, **kw))


async def _alert_farmer(db, thread, offer_price, qty, reason, offer_id=None):
    why_key = "why_" + reason if "why_" + reason in tx.T else "why_default"
    data = {"thread_id": thread.id, "listing_id": thread.listing_id, "reason": reason}
    if offer_id:  # the buyer's offer is still pending: the app can show Accept / Reject / Counter on the push
        data.update(offer_id=offer_id, actions=ESCALATION_ACTIONS)
    await _tell(db, thread.seller_id, "agent_escalation", "esc", data, voice=True,
                p=tx.num(offer_price), q=tx.num(qty), why=lambda lang: tx.t(why_key, lang))


async def _paused(db: AsyncSession, thread: NegotiationThread, now: datetime) -> bool:
    """After an escalation (an offer handed to the farmer) the agent waits ESCALATION_PAUSE for the farmer, unless
    the farmer already answered. Informational alerts (offer reached the alert price) don't pause it."""
    since = now - ESCALATION_PAUSE
    esc = (await db.execute(select(func.max(Notification.created_at)).where(
        Notification.user_id == thread.seller_id, Notification.type == "agent_escalation",
        Notification.data_json["thread_id"].astext == str(thread.id), Notification.data_json.has_key("offer_id"),
        Notification.created_at >= since))).scalar()
    if not esc:
        return False
    answered = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
        NegotiationMessage.thread_id == thread.id, NegotiationMessage.sender_id == thread.seller_id,
        NegotiationMessage.by_agent.is_(False), NegotiationMessage.created_at >= esc))).scalar()
    return not answered


async def _signals(db: AsyncSession, thread: NegotiationThread, listing: Listing, mandate, offer) -> Signals:
    s = Signals()
    # Outside option: the latest offer of each other trusted buyer still negotiating. It counts only while it
    # stands (not rejected) and covers this buyer's quantity: a 10-maund bid is no alternative to selling 100.
    # ponytail: a countered offer counts as standing until that buyer writes again.
    rows = (await db.execute(
        select(NegotiationOffer.thread_id, NegotiationOffer.offered_price_pkr, NegotiationOffer.offered_quantity_maund,
               NegotiationOffer.status)
        .join(NegotiationThread, NegotiationThread.id == NegotiationOffer.thread_id)
        .join(User, User.id == NegotiationThread.buyer_id)
        .where(NegotiationThread.listing_id == listing.id, NegotiationThread.status == "active",
               NegotiationThread.id != thread.id, NegotiationOffer.proposer_id == NegotiationThread.buyer_id,
               User.reliability_score >= mandate.min_buyer_score)
        .order_by(NegotiationOffer.created_at.desc()))).all()
    latest = {}
    for th_id, p, q, st in rows:
        latest.setdefault(th_id, (p, q, st))
    avail = listing.quantity_available_maund
    need = min(offer.offered_quantity_maund, avail)
    s.competing = max((p for p, q, st in latest.values() if st in ("pending", "superseded") and need <= q <= avail),
                      default=None)
    history = (await db.execute(select(NegotiationOffer).where(
        NegotiationOffer.thread_id == thread.id, NegotiationOffer.id != offer.id)
        .order_by(NegotiationOffer.created_at.desc()))).scalars().all()
    prev_buyer = next((o for o in history if o.proposer_id == thread.buyer_id), None)
    last_agent = next((o for o in history if o.proposer_id == thread.seller_id), None)
    s.buyer_raise = offer.offered_price_pkr - prev_buyer.offered_price_pkr if prev_buyer else None
    s.last_counter = last_agent.offered_price_pkr if last_agent else None
    s.market_price, s.forecast_change_pct = await _market(db, listing.crop_type)
    return s


MARKET_NAMES = {"corn": "Maize", "basmati rice": "Rice Basmati", "basmati": "Rice Basmati"}  # listing name -> AMIS


async def _market(db: AsyncSession, crop_type: str) -> tuple[Optional[float], Optional[float]]:
    """Today's Punjab median and the 7-day forecast move (Modules 6/7). Missing or week-old data -> (None, None).
    Plain "Rice" has no match on purpose: Basmati and IRRI prices differ about 2x."""
    try:
        from app.services import market_insights_service as mi, price_forecast as pf
        fc = await mi.price_forecast(db, MARKET_NAMES.get(crop_type.strip().lower(), crop_type))
        until = fc.get("based_on_data_until")
        if not until or datetime.fromisoformat(str(until)[:10]) < utcnow() - MARKET_MAX_AGE:
            return None, None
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
            await forward_unanswered(db, listing, mandate, now)
            await warn_deadlines(db, now, listing.id)
            if now < _naive_utc(mandate.deadline) and await _paused(db, thread, now):
                _agent_msg(db, thread, _say("The farmer is deciding on this chat. I have passed your new offer to them.",
                                            "کسان اس بات چیت پر فیصلہ کر رہے ہیں۔ آپ کی نئی آفر ان تک پہنچا دی ہے۔"))
                return False  # waiting for the farmer's answer to an escalation; the farmer gets the offer
            buyer = await db.get(User, thread.buyer_id)
            prior = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True)))).scalar()
            counters = (await db.execute(select(func.count()).select_from(NegotiationMessage).where(
                NegotiationMessage.thread_id == thread.id, NegotiationMessage.by_agent.is_(True),
                NegotiationMessage.message_type == "offer"))).scalar()
            d = decide(offer.offered_price_pkr, offer.offered_quantity_maund, listing.quantity_available_maund,
                       mandate, listing.category, (buyer.reliability_score or 0.0) if buyer else 0.0, now, counters,
                       await _signals(db, thread, listing, mandate, offer), listing.crop_type,
                       listing.min_partition_size_maund or 0.0)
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
                                    "یہ قیمت کسان کی قابلِ قبول قیمت سے بہت کم ہے۔ براہ کرم زیادہ قیمت کی آفر بھیجیں۔"),
                   "offer_rejected", offer.id)
        await _tell(db, thread.buyer_id, "offer_rejected", "b_rejected", {"thread_id": thread.id, "offer_id": offer.id})
    elif d.action == "counter":
        offer.status = "superseded"  # same as a human counter: one pending offer per thread
        counter = NegotiationOffer(thread_id=thread.id, proposer_id=thread.seller_id, offered_price_pkr=d.price,
                                   offered_quantity_maund=d.quantity, status="pending")
        db.add(counter)
        await db.flush()
        _agent_msg(db, thread, f"Counter offer: Rs. {d.price:g}/maund for {d.quantity:g} maund", "offer", counter.id)
        en, ur = [], []
        if "competing_offer" in d.notes:
            en.append("Another buyer has offered more for this crop."); ur.append("ایک اور خریدار نے اس فصل کی زیادہ قیمت لگائی ہے۔")
        elif "market_price" in d.notes and d.price > p:  # public data: the buyer can check why the ask is higher
            en.append("Today's Punjab mandi price is well above your offer.")
            ur.append("آج پنجاب کی منڈی کا ریٹ آپ کی آفر سے کافی زیادہ ہے۔")
        if d.reason == "split_not_allowed":
            en.append("The farmer sells the full quantity only."); ur.append("کسان صرف پوری مقدار بیچتے ہیں۔")
        elif d.reason == "leftover_too_small":
            en.append("What is left would be too little to sell, so please take all of it.")
            ur.append("باقی بچنے والی مقدار بیچنے کے لیے بہت کم ہوگی، اس لیے براہ کرم پوری مقدار لیں۔")
        en.append(f"I can do Rs. {d.price:g} per maund for {d.quantity:g} maund.")
        ur.append(f"میں {d.price:g} روپے فی من، {d.quantity:g} من پر سودا کر سکتا ہوں۔")
        _agent_msg(db, thread, _say(" ".join(en), " ".join(ur)))
        await _tell(db, thread.buyer_id, "offer_received", "b_counter", {"thread_id": thread.id, "offer_id": counter.id},
                    p=tx.num(d.price), q=tx.num(d.quantity))
    elif d.action == "accept":
        try:
            async with db.begin_nested():  # lost a race for the quantity -> tell this buyer, don't fail the request
                _agent_msg(db, thread, _say("Offer accepted! The deal is confirmed.", "آفر منظور! سودا طے ہو گیا۔"),
                           "offer_accepted", offer.id)  # before the deal line; rolled back with it on a lost race
                await _close(db, thread, listing, offer)
        except ValueError:
            left = (await db.execute(select(Listing.quantity_available_maund).where(Listing.id == listing.id))).scalar()
            offer.status = "rejected"
            _agent_msg(db, thread, _say(f"Sorry, another buyer just bought it. {left:g} maund left.",
                                        f"معذرت، ابھی ایک اور خریدار نے یہ مقدار خرید لی۔ {left:g} من باقی ہے۔"),
                       "offer_rejected", offer.id)
            await _tell(db, thread.buyer_id, "offer_rejected", "b_lost", {"thread_id": thread.id, "offer_id": offer.id})
            return
        offer.status = "accepted"
    elif d.action == "escalate":
        _agent_msg(db, thread, _say("I have passed this offer to the farmer to decide.",
                                    "میں نے یہ آفر کسان کو فیصلے کے لیے بھیج دی ہے۔"))
    if d.alert_farmer:
        await _alert_farmer(db, thread, p, q, d.reason, offer.id if d.action == "escalate" else None)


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
    if not mandate or not mandate.auto_accept_enabled or (buyer and (buyer.reliability_score or 0.0) < mandate.min_buyer_score):
        return False  # the farmer confirms by hand (they get 'offer_accepted')
    if listing.status != "active":  # sold or expired meanwhile: say so instead of a hollow "accepted"
        raise ValueError("Sorry, another buyer just bought this quantity. Please refresh the chat."
                         if listing.status == "sold" else "Sorry, this listing is no longer for sale.")
    if utcnow() >= _naive_utc(mandate.deadline):
        return False  # the daily cron hasn't expired it yet: after the deadline it's the farmer's call
    try:
        async with db.begin_nested():
            await _close(db, thread, listing, offer)
    except ValueError:  # another buyer took the quantity at the same moment: the whole accept fails cleanly
        raise ValueError("Sorry, another buyer just bought this quantity. Please refresh the chat.")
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
            await _tell(db, th.buyer_id, "listing_sold_out", "b_sold", {"thread_id": th.id, "listing_id": listing.id})
        elif any(o.offered_quantity_maund > left for o in pend):
            for o in pend:
                o.status = "superseded"
            _agent_msg(db, th, _say(f"Part of this crop was just sold. {left:g} maund left: please send a new offer.",
                                    f"اس فصل کا کچھ حصہ ابھی بک گیا۔ {left:g} من باقی ہے، براہ کرم نئی آفر بھیجیں۔"))
            await _tell(db, th.buyer_id, "listing_quantity_changed", "b_less",
                        {"thread_id": th.id, "listing_id": listing.id}, left=tx.num(left))


async def expire_listing(db: AsyncSession, listing: Listing) -> int:
    """SDS 'Negotiation Deadline Expired': close every open chat, listing -> expired, farmer gets a summary."""
    threads = await _open_threads(db, listing.id)
    best = await _best_offer(db, listing.id)
    for th in threads:
        for o in await _pending(db, th.id):
            o.status = "superseded"
        th.status = "closed_by_seller"
        _agent_msg(db, th, _say("The farmer's selling deadline has passed, so this negotiation is closed.",
                                "کسان کی فروخت کی آخری تاریخ گزر گئی، اس لیے یہ بات چیت بند کر دی گئی ہے۔"), "thread_closed")
        await _tell(db, th.buyer_id, "listing_expired", "b_expired", {"thread_id": th.id, "listing_id": listing.id})
    listing.status = "expired"
    await _tell(db, listing.farmer_id, "agent_expired", "exp", {"listing_id": listing.id}, voice=True,
                crop=listing.crop_type, n=len(threads), best=lambda lang: tx.price(best, lang))
    return len(threads)


async def _best_offer(db: AsyncSession, listing_id) -> Optional[float]:
    return (await db.execute(
        select(func.max(NegotiationOffer.offered_price_pkr))
        .join(NegotiationThread, NegotiationThread.id == NegotiationOffer.thread_id)
        .where(NegotiationThread.listing_id == listing_id,
               NegotiationOffer.proposer_id == NegotiationThread.buyer_id))).scalar()


async def _user_by_phone(db: AsyncSession, phone: str) -> Optional[User]:
    """Rows made by the Supabase trigger store the phone without '+' (see auth._find_user_by_phone)."""
    return (await db.execute(select(User).where(
        User.phone_number.in_([phone, phone.lstrip("+")])))).scalars().first()


async def forward_unanswered(db: AsyncSession, listing: Listing, mandate, now: datetime) -> int:
    """FR12.4: an alert the farmer neither opened nor answered in the chat within ESCALATION_PAUSE goes to the
    mandate's second contact (a ZaraiLink user: there is no SMS), once per alert.
    ponytail: runs on the next buyer offer and in the daily cron, so 'after 10 min' can mean hours; a
    per-minute scheduler (Vercel Schedules) would make it punctual."""
    phone = getattr(mandate, "secondary_contact_phone", None)
    if not phone:
        return 0
    contact = await _user_by_phone(db, phone)
    if not contact:
        return 0
    fwd, esc = aliased(Notification), Notification
    rows = (await db.execute(select(esc).where(
        esc.user_id == listing.farmer_id, esc.type == "agent_escalation",
        esc.data_json["listing_id"].astext == str(listing.id), esc.is_read.is_(False),
        esc.created_at <= now - ESCALATION_PAUSE, esc.created_at >= now - FORWARD_LOOKBACK,
        ~exists().where(fwd.type == "agent_escalation_forwarded",
                        fwd.data_json["escalation_id"].astext == cast(esc.id, String)),
        ~exists().where(  # the farmer answered in that chat (alerts without a chat have a null thread_id)
            NegotiationMessage.thread_id == cast(esc.data_json["thread_id"].astext, PG_UUID(as_uuid=True)),
            NegotiationMessage.sender_id == listing.farmer_id, NegotiationMessage.by_agent.is_(False),
            NegotiationMessage.created_at >= esc.created_at)))).scalars().all()
    farmer = await db.get(User, listing.farmer_id)
    name, fphone = (farmer.full_name or farmer.phone_number, farmer.phone_number) if farmer else ("", "")
    for n in rows:
        await _tell(db, contact.id, "agent_escalation_forwarded", "fwd",
                    {"listing_id": listing.id, "escalation_id": n.id, "farmer_phone": fphone}, voice=True,
                    farmer=name, crop=listing.crop_type, phone=fphone)
    return len(rows)


async def warn_deadlines(db: AsyncSession, now: datetime, listing_id=None) -> int:
    """FR12.4: deadline within WARN_AHEAD and the listing still for sale -> one alert to the farmer. Daily cron, and
    on every buyer offer for that listing so busy listings hear it on time."""
    sent = (select(Notification.id).where(
        Notification.user_id == Listing.farmer_id, Notification.type == "agent_escalation",
        Notification.data_json["listing_id"].astext == cast(Listing.id, String),
        Notification.data_json["reason"].astext == "deadline_near")).exists()
    listings = (await db.execute(
        select(Listing).join(ZaraiAgentMandate, ZaraiAgentMandate.listing_id == Listing.id)
        .where(Listing.agent_auto_negotiate.is_(True), Listing.status == "active",
               ZaraiAgentMandate.deadline > now, ZaraiAgentMandate.deadline <= now + WARN_AHEAD, ~sent,
               *([Listing.id == listing_id] if listing_id else []))
    )).scalars().all()
    for listing in listings:
        best = await _best_offer(db, listing.id)
        await _tell(db, listing.farmer_id, "agent_escalation", "near",
                    {"listing_id": listing.id, "reason": "deadline_near"}, voice=True,
                    crop=listing.crop_type, best=lambda lang, b=best: tx.price(b, lang))
    return len(listings)


async def sweep(db: AsyncSession, now: Optional[datetime] = None) -> dict:
    """Daily cron: expire, warn about tomorrow's deadlines, forward unanswered alerts, expire 48 h old offers."""
    now = now or utcnow()
    out = await expire_due(db, now)
    out["deadline_warnings"] = await warn_deadlines(db, now)
    rows = (await db.execute(
        select(Listing, ZaraiAgentMandate).join(ZaraiAgentMandate, ZaraiAgentMandate.listing_id == Listing.id)
        .where(Listing.agent_auto_negotiate.is_(True), Listing.status == "active",
               ZaraiAgentMandate.secondary_contact_phone.isnot(None)))).all()
    out["alerts_forwarded"] = sum([await forward_unanswered(db, listing, m, now) for listing, m in rows])
    from app.services.negotiation_service import expire_offers  # avoid an import cycle
    out["offers_expired"] = await expire_offers(db, now)
    return out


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


def log_summary(event: str, actor: str, buyer_name: Optional[str], price, qty, text_: Optional[str], lang: str) -> Optional[str]:
    """One readable line per audit-log row in `lang` (FR12.9); plain chat text is returned as it is."""
    key = "log_" + event
    if price is None or key not in tx.T:
        return text_
    who = {"farmer": tx.t("you", lang), "agent": tx.t("agent", lang)}.get(actor, buyer_name or tx.t("buyer", lang))
    return tx.t(key, lang, who=who, p=tx.num(price), q=tx.num(qty))


async def agent_log(db: AsyncSession, listing_id: uuid.UUID, user_id: Optional[uuid.UUID], admin: bool = False,
                    lang: str = "en") -> list[dict]:
    lang = tx.norm(lang)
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
    out = []
    for m, th, b, o in rows:
        actor = "agent" if m.by_agent else ("farmer" if m.sender_id == th.seller_id else "buyer")
        price, qty = (o.offered_price_pkr, o.offered_quantity_maund) if o else (None, None)
        out.append({"at": m.created_at, "thread_id": th.id, "buyer_id": th.buyer_id, "buyer_name": b.full_name,
                    "actor": actor, "event": m.message_type, "text": m.text_content, "price": price, "quantity": qty,
                    "offer_status": o.status if o else None,
                    "summary": log_summary(m.message_type, actor, b.full_name, price, qty, m.text_content, lang)})
    return out

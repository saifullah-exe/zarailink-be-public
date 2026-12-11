"""Listing rules shared by the farmer routes, the buyer market and the market-insights counts (app team's
2026-12-05 issues 4, 5, 7, 16): one definition of "for sale", the quantity limits, crop aliases, the province /
district cross-check, and the expiry sweep."""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import and_, func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.listing import Listing

MIN_QUANTITY_MAUND = 3
MAX_QUANTITY_MAUND = 100_000
CROP_ALIASES = {"corn": "Maize"}            # one crop, one name (Corn and Maize used to be two)
ISLAMABAD_NAMES = ("islamabad", "federal", "ict", "islamabad capital territory")  # profiles say one, listings the other


def pkt_today():
    return (datetime.utcnow() + timedelta(hours=5)).date()


def canonical_crop(name: str) -> str:
    n = " ".join(name.split())
    return CROP_ALIASES.get(n.lower(), n)


def crop_names(name: str) -> list[str]:
    """Every spelling that means this crop (for filters): 'Maize' -> ['maize', 'corn']."""
    c = canonical_crop(name).lower()
    return [c] + [a for a, v in CROP_ALIASES.items() if v.lower() == c]


def open_for_sale():
    """SQL condition: active, still has at least one minimum order in stock, and not past its harvest date or
    expiry. The buyer market and every count of "for sale" use this, so the numbers agree."""
    return and_(
        Listing.status == "active",
        Listing.quantity_available_maund >= Listing.min_partition_size_maund,
        or_(Listing.expected_harvest_dt.is_(None), Listing.expected_harvest_dt >= pkt_today()),
        or_(Listing.expires_at.is_(None), Listing.expires_at > datetime.utcnow()))


async def expire_due(db: AsyncSession) -> int:
    """active / paused listings past their harvest date or expires_at -> 'expired'. Returns how many."""
    res = await db.execute(
        update(Listing).where(
            Listing.status.in_(("active", "paused")),
            or_(Listing.expected_harvest_dt < pkt_today(),
                and_(Listing.expires_at.is_not(None), Listing.expires_at <= datetime.utcnow())))
        .values(status="expired", updated_at=func.now()).returning(Listing.id))
    return len(res.all())


# ---- province / district cross-check ("Kalam, Balochistan" -> Kalam is in Khyber Pakhtunkhwa) ----
PROVINCE_ALIASES = {
    "punjab": "Punjab", "sindh": "Sindh", "balochistan": "Balochistan", "baluchistan": "Balochistan",
    "khyber pakhtunkhwa": "Khyber Pakhtunkhwa", "kpk": "Khyber Pakhtunkhwa", "kp": "Khyber Pakhtunkhwa",
    "nwfp": "Khyber Pakhtunkhwa", "gilgit-baltistan": "Gilgit-Baltistan", "gilgit baltistan": "Gilgit-Baltistan",
    "gb": "Gilgit-Baltistan", "azad kashmir": "Azad Kashmir", "azad jammu and kashmir": "Azad Kashmir",
    "ajk": "Azad Kashmir", **{n: "Islamabad" for n in ISLAMABAD_NAMES}}
# one name per "|"; lowercase
_DISTRICTS = {
    "Punjab": "lahore|faisalabad|rawalpindi|multan|gujranwala|sialkot|sargodha|bahawalpur|sheikhupura|jhang|"
              "rahim yar khan|gujrat|kasur|sahiwal|okara|dera ghazi khan|muzaffargarh|khanewal|vehari|pakpattan|"
              "bahawalnagar|toba tek singh|mandi bahauddin|hafizabad|narowal|chiniot|jhelum|chakwal|attock|mianwali|"
              "khushab|bhakkar|layyah|rajanpur|lodhran|nankana sahib|murree|talagang|kot addu|taunsa|wazirabad",
    "Sindh": "karachi|hyderabad|sukkur|larkana|nawabshah|benazirabad|mirpur khas|jacobabad|shikarpur|khairpur|dadu|"
             "thatta|badin|sanghar|ghotki|umerkot|naushahro feroze|tando allahyar|tando muhammad khan|matiari|"
             "jamshoro|kashmore|sujawal|kambar",
    "Khyber Pakhtunkhwa": "peshawar|mardan|swat|kalam|mingora|abbottabad|mansehra|haripur|swabi|charsadda|nowshera|"
                          "kohat|bannu|dera ismail khan|lakki marwat|karak|hangu|chitral|dir|upper dir|lower dir|"
                          "buner|shangla|battagram|kohistan|tank|malakand|bajaur|mohmand|khyber|orakzai|kurram|"
                          "waziristan",
    "Balochistan": "quetta|gwadar|turbat|panjgur|kech|khuzdar|lasbela|hub|sibi|nasirabad|jaffarabad|dera bugti|"
                   "kalat|mastung|zhob|loralai|pishin|chaman|qila abdullah|qila saifullah|kharan|noshki|chagai|"
                   "washuk|awaran|barkhan|kohlu|musakhel|harnai|ziarat|jhal magsi",
    "Gilgit-Baltistan": "gilgit|skardu|hunza|ghizer|astore|diamer|ghanche|nagar",
    "Azad Kashmir": "muzaffarabad|mirpur|kotli|bhimber|bagh|poonch|rawalakot|neelum|sudhnoti|haveli",
    "Islamabad": "islamabad"}
DISTRICT_PROVINCE = {name: prov for prov, spec in _DISTRICTS.items() for name in spec.split("|")}


def province_of(text: Optional[str]) -> Optional[str]:
    return PROVINCE_ALIASES.get((text or "").strip().lower())


def check_location(pickup_location: Optional[str]) -> None:
    """Raise ValueError when "<district>, <province>" names a district that is in another province. Text we
    cannot read (no known province, unknown district) passes: the field is free text."""
    parts = [p.strip().lower() for p in (pickup_location or "").split(",") if p.strip()]
    if len(parts) < 2:
        return
    given = province_of(parts[-1])
    if not given:
        return
    for p in parts[:-1]:
        real = DISTRICT_PROVINCE.get(p)
        if real and real != given:
            raise ValueError(f"{p.title()} is in {real}, not {given}. Please check the pickup location.")

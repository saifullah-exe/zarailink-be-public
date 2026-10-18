"""ZaraiReels tag vocabulary. Pure, no I/O. Everything is lowercase snake_case."""
import re

CROP_TAGS = frozenset({
    "wheat", "rice", "cotton", "sugarcane", "maize", "potato", "onion", "tomato",
    "chickpea", "mustard", "mango", "citrus", "vegetables", "fodder",
})
TOPIC_TAGS = frozenset({
    "irrigation", "pest_control", "disease_management", "fertilizer", "soil_health",
    "salinity", "organic", "sowing", "seed_selection", "weed_control", "harvesting",
    "post_harvest", "machinery", "market_tips", "livestock", "weather", "rabi", "kharif",
})
DISEASE_TAG_RE = re.compile(r"^disease:[a-z0-9_]{2,50}$")


def slugify_disease(name: str) -> str:
    """'Leaf Rust' -> 'disease:leaf_rust'"""
    return "disease:" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# Month (1-12) -> topic tags boosted in that month (Pakistan's Rabi/Kharif calendar)
SEASON_TOPICS = {
    10: {"rabi", "sowing", "seed_selection"}, 11: {"rabi", "sowing", "seed_selection"},
    12: {"rabi", "irrigation", "fertilizer"}, 1: {"rabi", "irrigation", "fertilizer", "weed_control"},
    2: {"rabi", "irrigation", "fertilizer", "weed_control"}, 3: {"rabi", "pest_control", "irrigation"},
    4: {"harvesting", "post_harvest", "kharif", "sowing"}, 5: {"harvesting", "post_harvest", "kharif", "sowing"},
    6: {"kharif", "irrigation", "pest_control"}, 7: {"kharif", "irrigation", "pest_control"},
    8: {"kharif", "pest_control", "fertilizer"}, 9: {"kharif", "pest_control", "harvesting"},
}

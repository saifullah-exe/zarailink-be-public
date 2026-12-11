"""AMIS market (city) id -> district, for the Punjab markets AMIS publishes.

Generated 2026-10-18 from http://www.amis.pk/DistrictCities.aspx (district spellings tidied, e.g.
"TTSing" -> "Toba Tek Singh"). Markets missing here (Karachi, Hyderabad, Quetta, Gwadar, ...) are
outside Punjab; their district falls back to the city name and they are left out of Punjab averages.
"""

MARKET_DISTRICT = {
    1: "Lahore", 2: "Faisalabad", 3: "Gujranwala", 4: "Okara", 5: "Sargodha",
    6: "Rawalpindi", 7: "Multan", 8: "Rahim Yar Khan", 9: "Bhakkar", 10: "Sargodha",
    11: "Kasur", 13: "Sahiwal", 14: "Vehari", 15: "Vehari", 16: "Layyah",
    17: "Gujrat", 18: "Khanewal", 19: "Muzaffargarh", 20: "Bahawalpur", 21: "Toba Tek Singh",
    22: "Khanewal", 23: "Kasur", 24: "Pakpattan", 25: "Faisalabad", 26: "Pakpattan",
    27: "Bahawalnagar", 28: "Lodhran", 29: "Bahawalnagar", 30: "Bahawalnagar", 31: "Rawalpindi",
    32: "Vehari", 33: "Lodhran", 34: "Sahiwal", 35: "Lodhran", 36: "Dera Ghazi Khan",
    37: "Kasur", 38: "Kasur", 39: "Gujrat", 41: "Mandi Bahauddin", 42: "Gujrat",
    43: "Sialkot", 44: "Toba Tek Singh", 45: "Toba Tek Singh", 46: "Toba Tek Singh", 47: "Multan",
    48: "Multan", 49: "Khanewal", 50: "Khanewal", 51: "Khanewal", 52: "Bahawalpur",
    53: "Bahawalpur", 54: "Dera Ghazi Khan", 55: "Muzaffargarh", 56: "Rajanpur", 57: "Sialkot",
    58: "Narowal", 59: "Chakwal", 60: "Jhelum", 62: "Mianwali", 63: "Rajanpur",
    64: "Jhang", 66: "Rahim Yar Khan", 67: "Rahim Yar Khan", 68: "Muzaffargarh", 69: "Okara",
    70: "Nankana Sahib", 71: "Rahim Yar Khan", 72: "Faisalabad", 73: "Faisalabad", 74: "Faisalabad",
    75: "Faisalabad", 76: "Bahawalpur", 77: "Layyah", 78: "Sheikhupura", 79: "Okara",
    80: "Gujranwala", 81: "Chiniot", 82: "Jhang", 83: "Sheikhupura", 84: "Bhakkar",
    85: "Bahawalnagar", 87: "Chakwal", 88: "Gujranwala", 89: "Chakwal", 90: "Sheikhupura",
    91: "Gujranwala", 92: "Okara", 94: "Sargodha", 95: "Khanewal", 96: "Sialkot",
    97: "Nankana Sahib", 98: "Lahore", 99: "Attock", 100: "Nankana Sahib", 101: "Chiniot",
    102: "Okara", 103: "Okara", 104: "Hafizabad", 105: "Gujranwala", 106: "Hafizabad",
    107: "Hafizabad", 108: "Sheikhupura", 109: "Lahore", 110: "Lahore", 111: "Lahore",
    113: "Sheikhupura", 114: "Sheikhupura", 115: "Kasur", 116: "Kasur", 117: "Kasur",
    118: "Gujranwala", 119: "Gujranwala", 120: "Gujranwala", 121: "Mandi Bahauddin", 122: "Gujrat",
    123: "Sialkot", 124: "Narowal", 125: "Narowal", 126: "Attock", 127: "Gujrat",
    128: "Jhelum", 129: "Sargodha", 131: "Khushab", 132: "Khushab", 133: "Khushab",
    134: "Mianwali", 135: "Jhang", 136: "Multan", 137: "Sahiwal", 138: "Bahawalpur",
    139: "Bahawalnagar", 140: "Dera Ghazi Khan", 141: "Muzaffargarh", 142: "Sargodha",
}

PUNJAB_DISTRICTS = frozenset(MARKET_DISTRICT.values())

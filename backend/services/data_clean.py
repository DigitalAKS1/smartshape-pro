"""School data clean-up — pure functions (no DB), so the same rules run in tests,
in a one-off repair job and (later) at entry time.

Rules, in order of confidence:
  normalise  — tidy what is already there (spaces, stray punctuation, casing,
               pincode digits, one spelling per city, official state names)
  fill       — fill a BLANK field from the school's own data: pincode from the
               address, city from the address / end of the name / a shared
               pincode, state from the city or the pincode
A filled value is never overwritten with a guess.
"""
import collections
import re

PIN_RE = re.compile(r"(?<!\d)([1-9]\d{2})[\s-]?(\d{3})(?!\d)")
ROAD_RE = re.compile(r"^\W*(road|rd|marg|highway|bypass|by[- ]pass|chowk|gate|lane|street|nagar|enclave|colony)\b", re.I)

STATES = ["Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat",
          "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh",
          "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab",
          "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh",
          "Uttarakhand", "West Bengal", "Delhi", "Chandigarh", "Jammu and Kashmir", "Ladakh",
          "Puducherry"]


def _k(s) -> str:
    return re.sub(r"[^a-z]", "", str(s or "").lower())


STATE_ALIAS = {_k(s): s for s in STATES}
STATE_ALIAS.update({"wb": "West Bengal", "up": "Uttar Pradesh", "mp": "Madhya Pradesh",
                    "hp": "Himachal Pradesh", "tn": "Tamil Nadu", "uk": "Uttarakhand",
                    "jk": "Jammu and Kashmir", "jammukashmir": "Jammu and Kashmir",
                    "newdelhi": "Delhi", "nctofdelhi": "Delhi", "orissa": "Odisha",
                    "uttaranchal": "Uttarakhand", "pondicherry": "Puducherry",
                    "madhyapradeshindia": "Madhya Pradesh", "maharastra": "Maharashtra",
                    "tamilnadu": "Tamil Nadu", "telengana": "Telangana", "chattisgarh": "Chhattisgarh",
                    "uttrakhand": "Uttarakhand", "karnatka": "Karnataka", "rajsthan": "Rajasthan"})

_CS = {
    "Uttar Pradesh": "Noida, Greater Noida, Ghaziabad, Lucknow, Kanpur, Agra, Bareilly, Moradabad, Meerut, Varanasi, Prayagraj, Allahabad, Gorakhpur, Aligarh, Mathura, Jhansi, Shahjahanpur, Unnao, Mau, Bahraich, Pilibhit, Kasganj, Saharanpur, Ayodhya",
    "Maharashtra": "Mumbai, Navi Mumbai, Pune, Nagpur, Nashik, Thane, Vasai-Virar, Kolhapur",
    "Haryana": "Gurugram, Gurgaon, Faridabad, Panchkula, Sonipat, Panipat, Karnal, Ambala, Hisar, Rohtak, Rewari, Bhiwani",
    "Punjab": "Amritsar, Ludhiana, Pathankot, Jalandhar, Patiala, Bathinda, Mohali, Phagwara, Hoshiarpur",
    "West Bengal": "Kolkata, Howrah, Siliguri, Durgapur, Asansol, Hooghly, Malda, Murshidabad, Burdwan, Salt Lake, New Town, Kandi",
    "Rajasthan": "Jaipur, Udaipur, Jodhpur, Kota, Ajmer, Alwar, Bhiwadi, Bikaner",
    "Delhi": "Delhi, New Delhi", "Chandigarh": "Chandigarh", "Telangana": "Hyderabad, Secunderabad",
    "Tamil Nadu": "Chennai, Coimbatore, Madurai", "Karnataka": "Bengaluru, Bangalore, Mysuru, Mysore",
    "Gujarat": "Ahmedabad, Surat, Vadodara, Rajkot, Navsari", "Assam": "Guwahati",
    "Madhya Pradesh": "Indore, Bhopal, Gwalior, Jabalpur", "Bihar": "Patna, Muzaffarpur",
    "Jharkhand": "Ranchi, Jamshedpur", "Odisha": "Bhubaneswar, Cuttack, Bhadrak",
    "Uttarakhand": "Dehradun, Haridwar, Rudrapur, Haldwani", "Himachal Pradesh": "Shimla",
    "Jammu and Kashmir": "Jammu, Srinagar", "Chhattisgarh": "Raipur", "Kerala": "Kochi, Thiruvananthapuram",
}
CITY_STATE = {_k(c): st for st, cs in _CS.items() for c in cs.split(", ")}
CITY_NAME = {_k(c): c for cs in _CS.values() for c in cs.split(", ")}

# pincode prefix → state, only where the prefix is unambiguous
_PIN2 = {"11": "Delhi", "12": "Haryana", "13": "Haryana", "14": "Punjab", "15": "Punjab",
         "17": "Himachal Pradesh", "18": "Jammu and Kashmir", "19": "Jammu and Kashmir",
         "20": "Uttar Pradesh", "21": "Uttar Pradesh", "22": "Uttar Pradesh", "23": "Uttar Pradesh",
         "25": "Uttar Pradesh", "27": "Uttar Pradesh", "28": "Uttar Pradesh",
         "30": "Rajasthan", "31": "Rajasthan", "32": "Rajasthan", "33": "Rajasthan", "34": "Rajasthan",
         "36": "Gujarat", "37": "Gujarat", "38": "Gujarat", "39": "Gujarat",
         "41": "Maharashtra", "42": "Maharashtra", "43": "Maharashtra", "44": "Maharashtra",
         "45": "Madhya Pradesh", "46": "Madhya Pradesh", "47": "Madhya Pradesh", "48": "Madhya Pradesh",
         "49": "Chhattisgarh", "50": "Telangana", "56": "Karnataka", "57": "Karnataka",
         "58": "Karnataka", "59": "Karnataka", "61": "Tamil Nadu", "62": "Tamil Nadu",
         "63": "Tamil Nadu", "64": "Tamil Nadu", "67": "Kerala", "68": "Kerala", "69": "Kerala",
         "70": "West Bengal", "71": "West Bengal", "72": "West Bengal",
         "75": "Odisha", "76": "Odisha", "77": "Odisha", "78": "Assam", "80": "Bihar",
         "84": "Bihar", "85": "Bihar"}
_PIN3 = {"160": "Chandigarh", "400": "Maharashtra", "401": "Maharashtra", "402": "Maharashtra",
         "600": "Tamil Nadu", "601": "Tamil Nadu", "602": "Tamil Nadu", "603": "Tamil Nadu",
         "604": "Tamil Nadu", "730": "West Bengal", "731": "West Bengal", "732": "West Bengal",
         "733": "West Bengal", "734": "West Bengal", "735": "West Bengal", "736": "West Bengal",
         "740": "West Bengal", "741": "West Bengal", "742": "West Bengal", "743": "West Bengal",
         "248": "Uttarakhand", "263": "Uttarakhand", "201": "Uttar Pradesh", "226": "Uttar Pradesh"}

_ACR = {"dav", "dps", "kv", "jnv", "bvm", "gd", "kr", "mr", "sr", "dlf", "cbse", "icse", "ib", "ps",
        "rsd", "amm", "aps", "nps", "bcm", "gmn", "sd", "kps", "vps", "mps", "rps", "lps", "sps", "bps",
        "jp", "bk", "rn", "sn", "pp", "ss", "st", "dr", "pt", "ii", "iii", "iv", "jk", "up", "mp"}
_SMALL = {"of", "and", "the", "for", "in", "at", "on", "de", "la"}


def tidy(v) -> str:
    """Collapse spaces; drop stray edge punctuation (keeps a closing bracket / dot of 'St.')."""
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    s = re.sub(r"^[\s,;:\-–\"']+", "", s)
    s = re.sub(r"[\s,;:\-–\"']+$", "", s)
    return s


def tidy_address(v) -> str:
    """Like tidy(), but line breaks are kept — postal labels print them."""
    lines = [tidy(x) for x in str(v or "").replace("\r", "").split("\n")]
    return "\n".join(x for x in lines if x)


def smart_title(name: str) -> str:
    """Title-case an ALL-CAPS / all-lower name, keeping short acronyms (DAV, DPS, K.R.)."""
    out = []
    for i, w in enumerate(name.split(" ")):
        core = re.sub(r"[^a-z]", "", w.lower())
        if core in ("st", "dr", "pt", "sr", "mt", "smt", "sri", "shri"):
            out.append(w[:1].upper() + w[1:].lower())         # St. / Dr. / Pt.
        elif "." in w and len(core) <= 3:                     # K.R. / A.M.M.
            out.append(w.upper())
        elif core in _SMALL and i > 0:
            out.append(w.lower())
        elif core in _ACR or (2 <= len(core) <= 5 and not re.search(r"[aeiouy]", core)):
            out.append(w.upper())                             # DAV, NTPC, BCM — no vowels = acronym
        else:
            out.append("-".join(p[:1].upper() + p[1:].lower() for p in w.split("-")))
    return " ".join(out)


def clean_pincode(v) -> str:
    """'700 071' / '713204,' → 6 digits; anything else is returned tidied (left for a human)."""
    s = tidy(v)
    m = PIN_RE.fullmatch(re.sub(r"[^\d\s-]", "", s).strip()) if s else None
    return (m.group(1) + m.group(2)) if m else s


def state_from_pin(pin: str) -> str:
    return _PIN3.get(pin[:3]) or _PIN2.get(pin[:2]) or "" if re.fullmatch(r"[1-9]\d{5}", pin or "") else ""


def canon_state(v) -> str:
    """Official state name for a known spelling, else ''."""
    return STATE_ALIAS.get(_k(v), "")


def build_ctx(schools: list) -> dict:
    """Learn from the data set itself: the preferred spelling of each city, which
    state a city belongs to, and which city a pincode belongs to."""
    spell = collections.defaultdict(collections.Counter)
    for s in schools:
        c = re.sub(r"[\s\d]+$", "", tidy(s.get("city")))
        if c and not canon_state(c):
            spell[_k(c)][c if not (c.isupper() or c.islower()) else c.title()] += 1
    city_name = dict(CITY_NAME)
    for k, cnt in spell.items():
        if k and k not in city_name:
            city_name[k] = cnt.most_common(1)[0][0]
    cs = collections.defaultdict(collections.Counter)
    pc = collections.defaultdict(collections.Counter)
    for s in schools:
        ck = _k(re.sub(r"[\s\d]+$", "", tidy(s.get("city"))))
        st = canon_state(s.get("state"))
        if ck and st and ck in city_name:
            cs[ck][st] += 1
        pin = clean_pincode(s.get("pincode"))
        if re.fullmatch(r"[1-9]\d{5}", pin) and ck in city_name:
            pc[pin][ck] += 1
    city_state = dict(CITY_STATE)
    for ck, cnt in cs.items():
        top, n = cnt.most_common(1)[0]
        if ck not in city_state and n >= 2 and n / sum(cnt.values()) >= 0.9:
            city_state[ck] = top
    pin_city = {p: cnt.most_common(1)[0][0] for p, cnt in pc.items()
                if cnt.most_common(1)[0][1] / sum(cnt.values()) >= 0.9}
    # cities we are willing to recognise inside free text
    known = {k for k in city_name if len(k) >= 4 and (k in CITY_STATE or sum(spell[k].values()) >= 2)}
    known -= {"dwarka"}                                       # Delhi locality AND a Gujarat town
    return {"city_name": city_name, "city_state": city_state, "pin_city": pin_city, "known": known}


def find_city(text: str, ctx: dict) -> str:
    """The city a free-text address ends with: right-most known city that is not
    part of a road / locality name ('Rampur Road, Bareilly' → Bareilly)."""
    low = str(text or "").lower()
    best = None
    for k in ctx["known"]:
        name = ctx["city_name"][k].lower()
        for m in re.finditer(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", low):
            if ROAD_RE.match(low[m.end():]):
                continue
            cand = (m.end(), len(name), k)
            if best is None or cand > best:
                best = cand
    return best[2] if best else ""


def clean_school(s: dict, ctx: dict) -> dict:
    """{field: new_value} for one school doc (only fields that change). Adds
    '_why': {field: reason} so every change is explainable."""
    ch, why = {}, {}

    def put(f, v, reason):
        if v != (s.get(f) if s.get(f) is not None else "") and not (v == "" and not s.get(f)):
            ch[f] = v
            why[f] = reason

    name = tidy(s.get("school_name"))
    if name and (name.isupper() or name.islower()) and len(name) > 4:
        name = smart_title(name)
    if name:
        put("school_name", name, "tidy name")
    addr = tidy_address(s.get("address"))
    if s.get("address"):
        put("address", addr, "tidy address")

    pin = clean_pincode(s.get("pincode"))
    if s.get("pincode") not in (None, ""):
        put("pincode", pin, "pincode digits")
    if not pin:
        m = None
        for m in PIN_RE.finditer(addr):
            pass                                              # last 6-digit run in the address
        if m:
            pin = m.group(1) + m.group(2)
            put("pincode", pin, "pincode found in address")
    pin_ok = bool(re.fullmatch(r"[1-9]\d{5}", pin))

    raw_city = re.sub(r"[\s\d]+$", "", tidy(s.get("city")))
    raw_state = tidy(s.get("state"))
    state = canon_state(raw_state)
    city_k = _k(raw_city)
    if raw_city and canon_state(raw_city) and city_k not in ctx["city_name"]:
        state = state or canon_state(raw_city)                # a state typed in the City box
        city_k = ""
    if raw_state and not state and _k(raw_state) in ctx["city_state"]:
        state = ctx["city_state"][_k(raw_state)]              # a city typed in the State box
        city_k = city_k or _k(raw_state)

    src = ""
    if not city_k:
        city_k = find_city(addr, ctx)
        src = "city found in address"
    if not city_k and pin_ok and pin in ctx["pin_city"]:
        city_k, src = ctx["pin_city"][pin], "city from same pincode"
    if not city_k:
        tail = _k(re.split(r"[ ,]", name)[-1]) if name else ""
        two = _k(" ".join(re.split(r"[ ,]+", name)[-2:])) if name else ""
        hit = two if two in ctx["known"] else tail if tail in ctx["known"] else ""
        if hit and len(re.split(r"[ ,]+", name)) > 2:
            city_k, src = hit, "city at end of school name"
    city = ctx["city_name"].get(city_k, raw_city if not canon_state(raw_city) else "")
    put("city", city, src or "one spelling per city")

    if not state and city_k in ctx["city_state"]:
        state, src2 = ctx["city_state"][city_k], "state from city"
    elif not state and pin_ok and state_from_pin(pin):
        state, src2 = state_from_pin(pin), "state from pincode"
    else:
        src2 = "official state name"
    if state:
        put("state", state, src2)
    elif raw_state != (s.get("state") or ""):
        put("state", raw_state, "tidy state")
    if ch:
        ch["_why"] = why
    return ch

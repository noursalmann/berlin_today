"""Shared event model + helpers used by every source module."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib
import re

# The taxonomy the front-end filters on.
CATEGORIES = ["music", "nightlife", "art", "sport", "community", "market", "other"]

# Keyword -> category. First match wins. Used to normalise free-text tags
# (from ICS CATEGORIES, RSS categories, feed defaults, etc.) into our set.
_CATEGORY_KEYWORDS = [
    ("nightlife", ["nightlife", "club", "rave", "techno", "house", "dj", "party", "nacht", "afterhour"]),
    ("music", ["music", "musik", "concert", "konzert", "gig", "live music", "jam", "open mic",
               "open stage", "band", "jazz", "classical", "klassik", "chor", "choir", "song"]),
    ("art", ["art", "kunst", "exhibition", "ausstellung", "gallery", "galerie", "museum",
             "vernissage", "film", "kino", "cinema", "talk", "lesung", "reading", "theatre",
             "theater", "performance"]),
    ("sport", ["sport", "run", "lauf", "yoga", "fitness", "workout", "calisthenics",
               "hike", "wander", "swim", "schwimm", "cycl", "bike", "climb", "bouldern"]),
    ("community", ["community", "language", "sprach", "tandem", "meetup", "stammtisch", "workshop",
                   "kiez", "nachbarschaft", "volunteer", "repair", "swap"]),
    ("market", ["market", "markt", "flohmarkt", "flea", "trödel", "flowmarkt", "bazaar"]),
]


_CATEGORY_SET = set(CATEGORIES)


def normalise_category(*hints: str) -> str:
    """Map any free-text hints to one of CATEGORIES."""
    # 1) Honour an explicit tag if a hint already names a category.
    for h in hints:
        if h and h.strip().lower() in _CATEGORY_SET:
            return h.strip().lower()
    # 2) Otherwise match keywords at word boundaries (so "house" won't fire on
    #    "lighthouse", "run" won't fire on "Brunnen", etc.).
    blob = " ".join(h for h in hints if h).lower()
    for cat, words in _CATEGORY_KEYWORDS:
        if any(re.search(r"\b" + re.escape(w), blob) for w in words):
            return cat
    return "other"


# Strong cadence phrases → treat as recurring even without an iCal RRULE.
_RECUR_KEYWORDS = [
    "every ", "weekly", "wöchentlich", "monthly", "monatlich", "daily", "täglich",
    "jeden ", "jede ", "jeweils", "regelmäßig", "immer ",
    "mondays", "tuesdays", "wednesdays", "thursdays", "fridays", "saturdays", "sundays",
    "montags", "dienstags", "mittwochs", "donnerstags", "freitags", "samstags", "sonntags",
]


def looks_recurring(*hints: str) -> bool:
    blob = " ".join(h for h in hints if h).lower()
    return any(w in blob for w in _RECUR_KEYWORDS)


# "Free" / "donation" must be said ABOUT ENTRY, not just appear somewhere on the
# page. Whole-page substring matching made every Brotfabrik film "Donation"
# (the site menu has a "Spenden" link) or "free" (a film plot said "kostenlos").
# So: long text needs a real entry phrase; a short price field ("Kostenlos",
# "Spende", "free") counts on its own.
_NOT_FOR_ALL = r"(?!\s+(für|fuer|ab|bis|for|under|with)\b)"
_FREE_STRONG = __import__("re").compile(
    r"\b(der\s+)?eintritt(\s+ist)?\s*:?\s*(frei|kostenlos|kostenfrei|gratis)\b" + _NOT_FOR_ALL +
    r"|\b(freier|kostenloser|kostenfreier|bei\s+freiem)\s+eintritt\b"
    r"|\bteilnahme(\s+ist)?\s*:?\s*(kostenlos|kostenfrei|frei|gratis)\b" + _NOT_FOR_ALL +
    r"|\b(eintritt|teilnahme)\s+und\s+\w+\s+(sind\s+)?(frei|kostenlos)\b"
    r"|\b(kostenlose|kostenfreie|gebührenfreie)\s+(teilnahme|veranstaltung|führung|lesung|"
    r"vorstellung|vorführung|filmvorführung|konzert|workshop|vortrag)"
    r"|\b(free|no)\s+(entry|admission|entrance)\b|\bfree\s+of\s+charge\b|\bno\s+cover\b"
    r"|\b(entry|admission|entrance)(\s+is)?\s*:?\s*free\b" + _NOT_FOR_ALL +
    r"|\bfree\s+(event|concert|screening|show|talk|tour|guided tour|workshop|lecture|reading|"
    r"film|class|session|meetup|party)s?\b"
    r"|\b(is|are|it's)\s+free\b(?!\s+(for|to|of)\b)|\bfor\s+free\b|\bumsonst\s+und\s+draußen\b"
    r"|\bohne\s+eintritt\b"
    r"|\b(teilnahme|kosten)(pauschale|gebühr|beitrag|kosten)?\s*:?\s*(keine|keiner|entfällt|0\s?€|0,00\s?€)\b"
    r"|\b(die\s+|der\s+|das\s+)?(veranstaltung|teilnahme|lesung|führung|vorführung|konzert|ausstellung|"
    r"filmvorführung|vortrag|workshop|diskussion|event)\s+(ist|sind)\s+(kostenlos|kostenfrei|gratis|frei)\b" + _NOT_FOR_ALL +
    r"|\b(the\s+)?(event|participation|entry|admission|talk|screening|concert|workshop)\s+is\s+free(\s+of\s+charge)?\b",
    __import__("re").I)
_DONATION_STRONG = __import__("re").compile(
    r"\b(gegen|auf)\s+spende|\bspendenbasi|\bspende\s+(erbeten|erwünscht|willkommen|empfohlen)"
    r"|\bspenden\s+(erbeten|erwünscht|willkommen)|\bum\s+(eine\s+)?spende\s+wird\s+gebeten"
    r"|\beintritt\s*:?\s*(auf\s+)?spende|\bhutkasse|\bder\s+hut\s+geht|\bhut\s+geht\s+rum"
    r"|\bpay[- ]what[- ]you[- ](want|can)|\bpwyw\b|\bby\s+donation\b|\bspendenempfehlung"
    r"|\bdonations?\s+(welcome|appreciated|based|requested|encouraged)|\bsuggested\s+donation"
    r"|\bdonation[- ]based|\bsoli[- ]?beitrag|\bsoli[- ]?preis|\bfreiwillige[rn]?\s+(beitrag|spende)",
    __import__("re").I)
_SHORT = 60          # a price field / label, not prose
_FREE_WORD = __import__("re").compile(r"\b(frei|free|kostenlos|kostenfrei|gratis|umsonst)\b", __import__("re").I)
_FREE_NOT = __import__("re").compile(r"barriere|rollstuhl|frei\s+(für|ab|bis)|free\s+(for|to)\b|feel free", __import__("re").I)
_DONATION_WORD = __import__("re").compile(r"\b(spende|spenden|donation|donations|soli|hutkasse)\b", __import__("re").I)


def looks_free(*hints: str) -> bool:
    blob = " ".join(h for h in hints if h).strip()
    if _FREE_STRONG.search(blob):
        return True
    return len(blob) <= _SHORT and bool(_FREE_WORD.search(blob)) and not _FREE_NOT.search(blob)


def looks_donation(*hints: str) -> bool:
    blob = " ".join(h for h in hints if h).strip()
    if _DONATION_STRONG.search(blob):
        return True
    return len(blob) <= _SHORT and bool(_DONATION_WORD.search(blob))


import re as _re
_PRICE_RE = _re.compile(
    r'(?:€|eur\b|euro)\s?(\d{1,3}(?:[.,]\d{1,2})?)'      # € 5 / €5,50 / EUR 5
    r'|(\d{1,3}(?:[.,]\d{1,2})?)\s?(?:€|eur\b|euro)'     # 5€ / 5,50 EUR
    r'|(\d{1,3}),-{1,2}\s?(?:€|eur\b|euro)', _re.I)       # 5,- € / 5,-- EUR


def detect_price(*hints: str):
    """Find a price in text. Returns (display_str, min_value) or (None, None)."""
    text = " ".join(h for h in hints if h)
    vals = []
    for m in _PRICE_RE.finditer(text):
        num = (m.group(1) or m.group(2) or m.group(3) or "").replace(",", ".")
        try:
            v = float(num)
            if 0 < v < 1000:
                vals.append(v)
        except ValueError:
            pass
    if not vals:
        return None, None
    lo, hi = min(vals), max(vals)
    fmt = lambda v: f"{v:g}" if v == int(v) else f"{v:.2f}"      # €4.70, not €4.7
    disp = f"€{fmt(lo)}" if lo == hi else f"€{fmt(lo)}–{fmt(hi)}"
    return disp, lo


def resolve_free_price(text: str, default_free):
    """(is_free, price_display, price_value) from event text, using the source's
    default only when the text is silent.
    Precedence: explicit 'free' wording > donation/PWYW > explicit price > default."""
    if looks_free(text):
        return True, None, None
    if looks_donation(text):
        return True, "Donation", None
    disp, val = detect_price(text)
    if val is not None:
        return (val <= 0), disp, val           # a stated positive price ⇒ not free
    return default_free, None, None


# Berlin postal codes span 10115–14199. Potsdam (14400+) and every other German
# city fall outside that band, so a PLZ is the most reliable Berlin test.
_BERLIN_DISTRICTS = ("berlin", "kreuzberg", "neukölln", "neukoelln", "friedrichshain",
    "charlottenburg", "wilmersdorf", "schöneberg", "schoeneberg", "wedding", "moabit",
    "prenzlauer berg", "pankow", "lichtenberg", "marzahn", "hellersdorf", "treptow",
    "köpenick", "koepenick", "spandau", "reinickendorf", "steglitz", "zehlendorf",
    "tempelhof", "tiergarten", "gesundbrunnen", "weißensee", "weissensee", "adlershof",
    "mitte", "rummelsburg", "oberschöneweide", "kreuzberg")
_OTHER_CITIES = ("hamburg", "münchen", "munich", "köln", "cologne", "frankfurt",
    "stuttgart", "düsseldorf", "dortmund", "essen", "leipzig", "dresden", "hannover",
    "hanover", "nürnberg", "nuremberg", "bremen", "bonn", "münster", "karlsruhe",
    "mannheim", "wiesbaden", "kiel", "freiburg", "aachen", "mainz", "erfurt", "rostock",
    "kassel", "heidelberg", "potsdam", "eberswalde", "germering", "wien", "vienna",
    "zürich", "zurich", "graz", "linz", "salzburg", "innsbruck", "bielefeld", "wuppertal",
    "austria", "österreich", "oberösterreich", "schweiz", "switzerland", "nrw")
# District names that in practice only exist in Berlin. "Mitte", "Tiergarten",
# "Nord"/"Süd" are deliberately excluded — dozens of German cities have them.
_BERLIN_DISTINCTIVE = ("kreuzberg", "neukölln", "neukoelln", "friedrichshain",
    "prenzlauer berg", "charlottenburg", "wilmersdorf", "schöneberg", "schoeneberg",
    "wedding", "moabit", "pankow", "lichtenberg", "marzahn", "hellersdorf", "treptow",
    "köpenick", "koepenick", "spandau", "reinickendorf", "steglitz", "zehlendorf",
    "tempelhof", "gesundbrunnen", "weißensee", "weissensee", "adlershof", "rummelsburg",
    "britz", "buckow", "rudow", "wannsee", "grunewald", "lichterfelde", "mariendorf",
    "lankwitz", "karlshorst", "oberschöneweide")
_PLZ_RE = _re.compile(r"\b(\d{5})\b")


def berlin_status(venue: str, *texts: str) -> str:
    """'berlin' | 'other' | 'unknown'.

    A German 5-digit postcode is DECISIVE and outranks every word. "Aachen-Mitte"
    and "Rostock Mitte" contain a Berlin-sounding district name but sit at 52062
    and 18055, so the postcode has to win. Only when no postcode is present do we
    fall back to place names, and only distinctive ones ("Kreuzberg", never
    "Mitte", which nearly every German city has). Bare "Berlin" counts but
    "Berliner Straße" does not, since that street exists nationwide."""
    v = venue or ""
    plz = [int(x) for x in _PLZ_RE.findall(v)]
    if plz:                                     # decisive — no word can override it
        return "berlin" if any(10115 <= p <= 14199 for p in plz) else "other"
    blob = " ".join([v, *[t for t in texts if t]]).lower()
    if _re.search(r"\bberlin\b(?!er\s+(?:str|allee|platz|weg|damm|ring))", blob):
        return "berlin"
    if any(_re.search(r"\b" + _re.escape(d) + r"\b", blob) for d in _BERLIN_DISTINCTIVE):
        return "berlin"
    if any(_re.search(r"\b" + _re.escape(c) + r"\b", blob) for c in _OTHER_CITIES):
        return "other"
    return "unknown"


@dataclass
class Event:
    title: str
    start: str                      # ISO 8601 string, e.g. "2026-07-11T20:00:00+02:00"
    source: str                     # where it came from, e.g. "Resident Advisor"
    url: str = ""
    end: str | None = None
    venue: str | None = None
    area: str | None = None         # neighbourhood / city area if known
    category: str = "other"
    is_free: bool | None = None     # True / False / None (unknown)
    price: str | None = None        # free-text, e.g. "€7", "€8–12", "ticketed"
    price_value: float | None = None  # numeric min price in EUR (None = unknown)
    image: str | None = None
    description: str | None = None
    recurring: bool = False         # True = repeats on a schedule (weekly/monthly regular)
    recurrence: str | None = None   # human-readable cadence, e.g. "Weekly · Wed"
    dates: list | None = None       # every real date of a collapsed series (YYYY-MM-DD)
    translated: bool = False
    # Provenance of `start`. Only these are real event datetimes read from a
    # source that states when the event happens:
    #   ical    - VEVENT DTSTART
    #   jsonld  - schema.org Event.startDate
    #   page    - date+time parsed off the event's own page
    #   llm     - read off the event page by the extraction model
    # "publish" means the value is an RSS publish timestamp, i.e. NOT an event
    # time; such events must never be published.
    date_source: str = "publish"        # where `start` came from (ical/jsonld/page/daypage…)
    # set by sources/classify.py
    title_orig: str | None = None       # original title when `title` was rewritten in English
    kind: str | None = None             # exhibition / music / talk / … / support
    audience: str | None = None         # everyone / kids / seniors / group / women / men
    summary: str | None = None          # one plain line on what happens
    classified_by: str | None = None    # "ai" or "rules"

    def key(self) -> str:
        """Stable identity for de-duplication (title + day + venue)."""
        day = (self.start or "")[:10]
        raw = f"{_slug(self.title)}|{day}|{_slug(self.venue or '')}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.key()
        return d


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def dedupe(events: list[Event]) -> list[Event]:
    seen: dict[str, Event] = {}
    for ev in events:
        k = ev.key()
        # Prefer the richer record if we see the same event twice.
        if k not in seen or _richness(ev) > _richness(seen[k]):
            seen[k] = ev
    return list(seen.values())


def _richness(ev: Event) -> int:
    return sum(bool(x) for x in (ev.url, ev.venue, ev.image, ev.description, ev.price))


def to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()

# ---------------------------------------------------------------- districts
# Approximate PLZ -> Bezirk. Berlin postcodes do cross borough lines, so treat
# this as "good enough to filter by", not as an authoritative boundary.
_DISTRICT_PLZ = {
    "Mitte": {10115, 10117, 10119, 10178, 10179, 10551, 10553, 10555, 10557, 10559,
              13347, 13349, 13351, 13353, 13355, 13357, 13359},
    "Friedrichshain-Kreuzberg": {10243, 10245, 10247, 10249, 10961, 10963, 10965,
                                 10967, 10969, 10997, 10999},
    "Pankow": {10405, 10407, 10409, 10435, 10437, 10439, 13086, 13087, 13088, 13089,
               13125, 13127, 13129, 13156, 13158, 13159, 13187, 13189},
    "Charlottenburg-Wilmersdorf": {10585, 10587, 10589, 10623, 10625, 10627, 10629,
                                   10707, 10709, 10711, 10713, 10715, 10717, 10719,
                                   13627, 13629, 14050, 14052, 14053, 14055, 14057, 14059},
    "Spandau": {13581, 13583, 13585, 13587, 13589, 13591, 13593, 13595, 13597, 13599},
    "Steglitz-Zehlendorf": {12163, 12165, 12167, 12169, 12203, 12205, 12207, 12209,
                            12247, 12249, 14109, 14129, 14163, 14165, 14167, 14169,
                            14193, 14195, 14199},
    "Tempelhof-Schöneberg": {10777, 10779, 10781, 10783, 10785, 10787, 10789, 10823,
                             10825, 10827, 10829, 12099, 12101, 12103, 12105, 12107,
                             12109, 12157, 12159, 12161, 12277, 12279, 12305, 12307, 12309},
    "Neukölln": {12043, 12045, 12047, 12049, 12051, 12053, 12055, 12057, 12059,
                 12347, 12349, 12351, 12353, 12355, 12357, 12359},
    "Treptow-Köpenick": {12435, 12437, 12439, 12459, 12487, 12489, 12524, 12526, 12527,
                         12555, 12557, 12559, 12587, 12589},
    "Marzahn-Hellersdorf": {12619, 12621, 12623, 12627, 12629, 12679, 12681, 12683,
                            12685, 12687, 12689},
    "Lichtenberg": {10315, 10317, 10318, 10319, 10365, 10367, 10369,
                    13051, 13053, 13055, 13057, 13059},
    "Reinickendorf": {13403, 13405, 13407, 13409, 13435, 13437, 13439, 13465, 13467,
                      13469, 13503, 13505, 13507, 13509},
}
_PLZ2DIST = {plz: name for name, plzs in _DISTRICT_PLZ.items() for plz in plzs}
# Neighbourhood words that appear in venue strings without a postcode
_DISTRICT_WORDS = [
    ("kreuzberg", "Friedrichshain-Kreuzberg"), ("friedrichshain", "Friedrichshain-Kreuzberg"),
    ("neukölln", "Neukölln"), ("neukoelln", "Neukölln"), ("britz", "Neukölln"),
    ("prenzlauer", "Pankow"), ("pankow", "Pankow"), ("weißensee", "Pankow"),
    ("wedding", "Mitte"), ("moabit", "Mitte"),
    ("charlottenburg", "Charlottenburg-Wilmersdorf"), ("wilmersdorf", "Charlottenburg-Wilmersdorf"),
    ("schöneberg", "Tempelhof-Schöneberg"), ("tempelhof", "Tempelhof-Schöneberg"),
    ("steglitz", "Steglitz-Zehlendorf"), ("zehlendorf", "Steglitz-Zehlendorf"),
    ("köpenick", "Treptow-Köpenick"), ("treptow", "Treptow-Köpenick"),
    ("lichtenberg", "Lichtenberg"), ("marzahn", "Marzahn-Hellersdorf"),
    ("hellersdorf", "Marzahn-Hellersdorf"), ("spandau", "Spandau"),
    ("reinickendorf", "Reinickendorf"), ("tegel", "Reinickendorf"),
]


def berlin_district(*texts: str) -> str | None:
    """Best-effort Bezirk for an event, from its venue postcode or neighbourhood."""
    blob = " ".join(t for t in texts if t)
    for m in _PLZ_RE.finditer(blob):
        d = _PLZ2DIST.get(int(m.group(1)))
        if d:
            return d
    if _PLZ_RE.search(blob):        # a postcode was present but not a Berlin one
        return None
    low = blob.lower()
    for word, dist in _DISTRICT_WORDS:
        if word in low:
            return dist
    return None

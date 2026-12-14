"""Neighbourhood centres that publish their programme through the same WordPress
event plugin ("jem-public"): one dated session per row, with the offer's title,
room, categories and target groups.

  • /wp-json/jem-public/v1/days lists every session for the next three months;
  • each offer's own page (read once, again only when the offer changes) gives
    the description, the price wording and, for centres with several houses,
    the address.

Kept: sessions open to adults. Dropped here already: cancelled sessions, offers
only for children, teenagers, parents or older people, and advice / self-help
offers (her rule). Free only when the offer says so; a stated price or a
donation is kept as such so the free-only filter drops it; no price wording at
all leaves the price unknown, which the free-only filter also drops.
A failing site returns nothing and never sinks a run.
"""
from __future__ import annotations

import html as _html
import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .base import Event, detect_price, looks_donation

_BERLIN = ZoneInfo("Europe/Berlin")
_UA = {"User-Agent": "Mozilla/5.0 (berlin_today; free-events list)"}
_CACHE = Path(__file__).resolve().parent.parent / "docs" / ".jem_cache.json"

# address = the house itself when every session happens there; None when the
# centre runs several houses (then each offer page names its place).
SITES = [
    {"domain": "nachbarschaftshaus.de", "name": "Nachbarschaftshaus Urbanstraße",
     "address": "Urbanstraße 21, 10961 Berlin"},
    {"domain": "rudi-nachbarschaftshaus.de", "name": "RuDi Nachbarschaftszentrum",
     "address": "Modersohnstraße 55, 10245 Berlin"},
    {"domain": "nbh-neukoelln.de", "name": "Nachbarschaftsheim Neukölln", "address": None,
     "rooms": {"Körnerkiez": "Nachbarschaftshaus am Körnerpark, Schierker Straße 53a",
               "Schillerkiez": "Nachbarschaftstreff Schillerkiez, Mahlower Straße 27, 12049 Berlin"}},
    {"domain": "moabiter-ratschlag.de", "name": "Moabiter Ratschlag", "address": None,
     "rooms": {"Stadtschloss Moabit-Stadtteilzentrum": "Stadtschloss Moabit, Rostocker Straße 32, 10553 Berlin",
               "Stephans - Der Nachbarschaftsladen": "Stephans Nachbarschaftsladen, Stendaler Straße 9, 10559 Berlin"}},
    {"domain": "stz-pankow.de", "name": "Stadtteilzentrum Pankow",
     "address": "Schönholzer Straße 10, 13187 Berlin"},
    {"domain": "stz-buckow.de", "name": "Stadtteilzentrum Buckow",
     "address": "Christoph-Ruden-Straße 9, 12349 Berlin"},
    {"domain": "amtshaus-buchholz.de", "name": "Amtshaus Buchholz", "address": None},
    {"domain": "gwv-haselhorst.de", "name": "Gemeinwesenverein Haselhorst", "address": None,
     "rooms": {"Treffpunkt Burscheider Weg": "Treffpunkt Burscheider Weg, Burscheider Weg 21, 13599 Berlin",
               "Stadtteilladen Hakenfelde": "Stadtteilladen Hakenfelde, Streitstraße 60, 13587 Berlin",
               "Sporthalle Bernd-Ryke-Grundschule": "Sporthalle Bernd-Ryke-Grundschule, Daumstraße 12, 13599 Berlin"}},
]
SOURCE = "web:Neighbourhood centres ({})"

_ADULT = re.compile(r"erwachsen|offen für alle|^alle$|frauen|männer|migrant|geflüchtete|multikult", re.I)
_NOT_ADULT = re.compile(r"kind|jugend|senior|ältere|eltern|famil|schwanger|0-3|mädchen|baby", re.I)
_SKIP_CAT = re.compile(r"beratung|hilfe|selbsthilfe|kinder|familie|ältere|mädchen|jugend", re.I)
_SKIP_TITLE = re.compile(r"beratung|sprechstunde|selbsthilfe|krabbel|eltern|baby|kita|hausaufgab|"
                         r"senior|rentner|hebamme|stillcaf|formularhilfe|behörden|für kids|\bkids\b|angehörige|älter werden|"
                         r"\(ab \d+ jahre", re.I)
_FREE = re.compile(r"kostenlos|kostenfrei|gebührenfrei|eintritt frei|freier eintritt|ohne kosten|"
                   r"keine kosten|teilnahme ist frei|gratis|free of charge|umsonst", re.I)
# "free" that is about something else: a free trial class, free food or childcare
_NOT_ENTRY = re.compile(r"(kostenlos|kostenfrei|gratis)\w*\s+(schnupper|probe|essen|kinderbetreuung|getränk|snack|"
                        r"kaffee|wlan|material|parkpl)\w*|(schnupper|probe)\w*\s*:?\s*(ist\s+)?(kostenlos|kostenfrei|gratis)", re.I)
_OUTSIDE = re.compile(r"^(in berlin|im kiez|in der nachbarschaft|unterwegs)$", re.I)
_ADDR = re.compile(r"([A-ZÄÖÜ][A-Za-zäöüß\-\. ]{2,40}(?:straße|strasse|str\.|weg|damm|allee|platz|"
                   r"ufer|ring|chaussee|zeile|steig|gasse|markt))\s*(\d+[a-zA-Z]?(?:\s*[-–/]\s*\d+[a-zA-Z]?)?)"
                   r",?\s*(1[0-4]\d{3})\s*Berlin")


def _get(url: str, timeout: int = 25) -> str:
    raw = urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=timeout).read(8_000_000)
    return raw.decode("utf-8", "ignore")


def _text(fragment: str) -> str:
    fragment = re.sub(r"<(script|style|nav|footer|header|aside|form)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _offer_page(url: str) -> dict:
    """Description and the first address inside the offer's own content."""
    h = _get(url)
    main = re.search(r"<(main|article)\b.*?</\1>", h, re.S | re.I)
    body = _text(main.group(0) if main else h)
    body = re.split(r"Beitrag teilen|Share this|Teilen Sie", body)[0]
    addr = None
    for m in _ADDR.finditer(body):                 # only a place introduced as the place
        if re.search(r"(ort|wo|treffpunkt|adresse|veranstaltungsort)\s*:?\s*[^.:]{0,60}$", body[max(0, m.start() - 70):m.start()], re.I):
            addr = f"{m.group(1).strip()} {m.group(2)}, {m.group(3)} Berlin"
            break
    return {"text": body[:3000], "address": addr}


def _load() -> dict:
    try:
        return json.loads(_CACHE.read_text("utf-8"))
    except Exception:
        return {}


def _keep(day: dict) -> bool:
    if day.get("status") != "active":
        return False
    o = day.get("offer") or {}
    groups = [_html.unescape(c.get("name", "")) for c in o.get("target_group") or []]
    cats = [_html.unescape(c.get("name", "")) for c in o.get("offer_category") or []]
    if groups and not any(_ADULT.search(g) for g in groups):
        return False
    if any(_SKIP_CAT.search(c) for c in cats) or _SKIP_TITLE.search(o.get("title") or ""):
        return False
    return True


def fetch(horizon_days: int = 60) -> list[Event]:
    cache = _load()
    events: list[Event] = []
    now = datetime.now(_BERLIN)
    for site in SITES:
        dom = site["domain"]
        try:
            days = json.loads(_get(f"https://{dom}/wp-json/jem-public/v1/days")).get("days") or []
        except Exception as exc:
            print(f"  ! {dom}: {str(exc)[:60]}")
            continue
        n = 0
        for d in days:
            if not _keep(d):
                continue
            try:
                start = datetime.fromisoformat(f"{d['date']}T{d['start']}").replace(tzinfo=_BERLIN)
            except Exception:
                continue
            if start < now or (start - now).days > horizon_days:
                continue
            o = d["offer"]
            key = f"{dom}:{o['id']}"
            c = cache.get(key)
            if not c or c.get("modified") != o.get("modified"):
                try:
                    c = {"modified": o.get("modified"), **_offer_page(o["url"])}
                    cache[key] = c
                    time.sleep(0.4)
                except Exception:
                    continue
            text = c.get("text") or ""
            room = (d.get("room") or {})
            room_name = _html.unescape(((room.get("parent") or {}).get("name") or room.get("name") or "").strip())
            rooms = site.get("rooms") or {}
            if room_name in rooms:
                venue = f"{site['name']}, {rooms[room_name]}"
            else:
                outside = bool(_OUTSIDE.match(room_name))
                place = c.get("address") or (None if outside else site["address"])
                venue = ", ".join(x for x in (site["name"], room_name if room_name and room_name not in site["name"] else "", place) if x)
            price, pval = detect_price(text)
            entry = _NOT_ENTRY.sub(" ", text)
            if pval:
                free = False
            elif _FREE.search(entry):
                free, price = True, ("Free — donation welcome" if re.search(r"spende", text, re.I) else None)
            elif looks_donation(text):
                free, price = True, "Donation"
            else:
                free = None
            end = None
            if d.get("end"):
                try:
                    end = datetime.fromisoformat(f"{d['date']}T{d['end']}").replace(tzinfo=_BERLIN).isoformat()
                except Exception:
                    end = None
            events.append(Event(
                title=_html.unescape(o["title"]).strip(), start=start.isoformat(), end=end,
                source=SOURCE.format(site["name"]), url=o["url"], venue=venue, category="community",
                is_free=free, price=price, price_value=pval,
                description=text[:600] or None, date_source="ical"))
            n += 1
        print(f"  ✓ {site['name']}: {n} sessions")
    try:
        _CACHE.write_text(json.dumps(cache, ensure_ascii=False), "utf-8")
    except Exception:
        pass
    return events

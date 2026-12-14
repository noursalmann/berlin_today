"""Radar (radar.squat.net): the shared calendar of Berlin's self-organised
spaces — collective cafés and bars, social centres, info shops, squats.
Many venues on Stressfaktor's project list post their programme here, and Radar
has a public data interface (Stressfaktor itself refuses automatic reading).

One request per 50 events, a pause between requests. Each dated occurrence
becomes one event; multi-day spans (a film series described once for months)
are skipped because their real dates are only in the text. Free only when the
text says so; donation / "soli" wording is kept as "Donation" so the free-only
filter drops it; no price wording leaves the price unknown (the price check then
reads the event's own Radar page).
"""
from __future__ import annotations

import html as _html
import json
import re
import time
import urllib.request
from datetime import datetime, timezone

from .base import Event, detect_price

_UA = {"User-Agent": "Mozilla/5.0 (berlin_today; free-events list)"}
_API = ("https://radar.squat.net/api/1.2/search/events.json?facets%5Bcity%5D%5B%5D=Berlin"
        "&limit=50&offset={off}")
SOURCE = "web:Radar (self-organised spaces)"

_FREE = re.compile(r"kostenlos|kostenfrei|eintritt\s*(ist\s*)?frei|freier eintritt|free entry|entry\s*(is\s*)?free|"
                   r"admission\s*(is\s*)?free|umsonst|gratis|free of charge", re.I)
_DONATION = re.compile(r"spende|donation|\bsoli\b|soli-|solibeitrag|tresen|hutkasse|pay what|pwyc|pwyw", re.I)
_CAT = {"film": "film", "concert": "music", "music": "music", "party": "party", "talk": "talk",
        "discussion": "talk", "presentation": "talk", "reading": "talk", "exhibition": "exhibition",
        "workshop": "workshop", "theater": "theatre", "food": "community", "bar/cafe": "community",
        "meeting": "community", "action": "community"}


def _text(h: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def _venue(v: dict) -> str | None:
    off = v.get("offline") or []
    if not off:
        return None
    t = re.sub(r"\s+", " ", off[0].get("title") or "").strip()
    return re.sub(r"\s*\b(Germany|Deutschland)$", "", t).strip() or None


def fetch(horizon_days: int = 60) -> list[Event]:
    items: dict = {}
    for off in range(0, 1500, 50):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(_API.format(off=off), headers=_UA), timeout=90).read()
            res = json.loads(raw).get("result") or {}
        except Exception as exc:
            print(f"  ! Radar offset {off}: {str(exc)[:60]}")
            break
        items.update(res)
        if len(res) < 50:
            break
        time.sleep(1.0)

    now = datetime.now(timezone.utc)
    events: list[Event] = []
    for v in items.values():
        venue = _venue(v)
        if not venue:
            continue                                   # online or no place given
        body = _text((v.get("body") or {}).get("value"))
        title = _html.unescape(v.get("title") or "").strip()
        if not title:
            continue
        cats = [c.get("name", "").lower() for c in v.get("category") or []]
        category = next((_CAT[c] for c in cats if c in _CAT), "community")
        price, pval = detect_price(body)
        if pval:
            free = False
        elif _FREE.search(body) and not _DONATION.search(body):
            free, price = True, None
        elif _DONATION.search(body):
            free, price = True, "Donation"
        else:
            free = None
        for dt in v.get("date_time") or []:
            try:
                start = datetime.fromisoformat(dt["time_start"])
                end = datetime.fromisoformat(dt["time_end"]) if dt.get("time_end") else None
            except Exception:
                continue
            if (dt.get("duration") or 0) > 36 * 3600:
                continue
            if start < now or (start - now).days > horizon_days:
                continue
            events.append(Event(
                title=title, start=start.isoformat(), end=end.isoformat() if end else None,
                source=SOURCE, url=v.get("url"), venue=venue, category=category,
                is_free=free, price=price, price_value=pval,
                description=body[:600] or None, date_source="ical"))
    print(f"  ✓ Radar: {len(items)} listings, {len(events)} dated events")
    return events

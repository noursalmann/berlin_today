"""Berlin events of the political foundations, read from their own calendars.

  Friedrich-Ebert-Stiftung (fes.de)      – nationwide list, 20 per page; each event
                                           has its own calendar file (<event>.ics).
  Rosa-Luxemburg-Stiftung (rosalux.de)   – nationwide list; each event page links
                                           its own calendar file.
  Heinrich-Böll-Stiftung (calendar.boell.de) – nationwide list with each event's
                                           start/end time and city in the page.

Only events whose list entry names Berlin are read (no online ones, nothing
cancelled). Times and places come from each event's calendar file; whether it
is free is decided later from the event page (price check), like every source.
A broken page returns [] and never sinks a run.
"""
from __future__ import annotations

import html as _html
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

from zoneinfo import ZoneInfo

from .base import Event
from . import ics_feeds

_BERLIN = ZoneInfo("Europe/Berlin")

_UA = {"User-Agent": "Mozilla/5.0 (berlin_today; free-events list)"}


def _get(url: str, timeout: int = 30) -> bytes:
    last = None
    for _ in range(2):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=timeout).read()
        except Exception as exc:          # one retry: slow first answers are common
            last = exc
            time.sleep(2)
    raise last


def _text(fragment: str) -> str:
    t = re.sub(r"<[^>]+>", " | ", fragment)
    return re.sub(r"(\|\s*)+", "| ", re.sub(r"\s+", " ", _html.unescape(t)))


def _from_ics(ics_url: str, page_url: str, name: str, now, horizon) -> list[Event]:
    try:
        evs = ics_feeds._parse(_get(ics_url), name, "talk", None, False, now, horizon)
    except Exception as exc:
        print(f"  ! {name}: {ics_url} failed: {exc}")
        return []
    for e in evs:
        e.url = page_url
        if e.venue and re.match(r"^\s*online\b", e.venue, re.I):
            e.venue = "Online"            # dropped later by the on-site-only rule
    return evs


# ---------------------------------------------------------------- FES
_FES = "https://www.fes.de/veranstaltungen"


def _fes(now, horizon, max_pages: int = 12) -> list[Event]:
    seen_pages, todo, berlin = set(), [_FES], {}
    while todo and len(seen_pages) < max_pages:
        url = todo.pop(0)
        if url in seen_pages:
            continue
        seen_pages.add(url)
        try:
            page = _get(url).decode("utf-8", "ignore")
        except Exception as exc:
            print(f"  ! FES list page failed: {exc}")
            break
        ids = list(dict.fromkeys(re.findall(r'veranstaltungsdetail/(\d+)"', page)))
        for i in ids:
            j = page.find(f'veranstaltungsdetail/{i}"')
            block = _text(page[max(0, j - 1600):j])
            block = block.split("Anmelden |")[-1]          # only this event's teaser
            if re.search(r"\|\s*Berlin\s*\|", block) and not re.search(r"\|\s*Online\s*\|", block):
                berlin[i] = f"{_FES}/veranstaltungsdetail/{i}"
        for nxt in re.findall(r'href="(/veranstaltungen\?[^"]*pagination%5D%5Bpage%5D=\d+[^"]*)"', page):
            u = urljoin(_FES, _html.unescape(nxt))
            if u not in seen_pages and u not in todo:
                todo.append(u)
    out: list[Event] = []
    with ThreadPoolExecutor(6) as ex:
        for evs in ex.map(lambda kv: _from_ics(kv[1] + ".ics", kv[1], "Friedrich-Ebert-Stiftung", now, horizon),
                          berlin.items()):
            out.extend(evs)
    return out


# ---------------------------------------------------------------- RLS
_RLS = "https://www.rosalux.de/veranstaltungen"


_MONTHS = {m: i for i, m in enumerate(["januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
                                       "september", "oktober", "november", "dezember"], 1)}
_ADDR = re.compile(r"([A-ZÄÖÜ][\wäöüß.\- ]{2,40}(?:straße|str\.|platz|allee|damm|weg|ufer|ring|chaussee|markt)"
                   r"\s*\d+[a-zA-Z]?(?:-\d+)?,?\s*1[0-4]\d{3}(?:\s*Berlin)?)")


def _rls_one(path: str, now, horizon, teaser: dict | None = None) -> list[Event]:
    page_url = urljoin(_RLS, _html.unescape(path))
    try:
        page = _get(page_url).decode("utf-8", "ignore")
    except Exception as exc:
        print(f"  ! RLS event page failed: {exc}")
        return []
    m = re.search(r'href="([^"]*/veranstaltung/ical/[^"]+)"', page)
    if m and "/ical/news_" not in m.group(1):
        return _from_ics(urljoin(page_url, _html.unescape(m.group(1))), page_url.split("?")[0],
                         "Rosa-Luxemburg-Stiftung", now, horizon)
    # some entries have an empty calendar file: use the list entry's date and time
    # and the address written on the event page
    t = teaser or {}
    try:
        mon = _MONTHS[t.get("month", "").lower()]
        hh, mm = (t.get("time") or "").split(":") if t.get("time") else (None, None)
        if hh is None:
            return []                           # no time given: never guess one
        start = datetime(int(t["year"]), mon, int(t["day"]), int(hh), int(mm), tzinfo=_BERLIN)
    except Exception:
        return []
    if not (now - timedelta(days=1) <= start <= horizon):
        return []
    a = _ADDR.search(_text(page))
    from .base import to_iso
    return [Event(date_source="page", title=t.get("title") or "Event", start=to_iso(start), end=None,
                  venue=a.group(1).strip() if a else None, source="cal:Rosa-Luxemburg-Stiftung",
                  url=page_url.split("?")[0], category="talk", is_free=None, price=None, price_value=None,
                  description=t.get("about") or None, recurring=False, recurrence=None)]


def _rls(now, horizon) -> list[Event]:
    try:
        page = _get(_RLS).decode("utf-8", "ignore")
    except Exception as exc:
        print(f"  ! RLS list failed: {exc}")
        return []
    paths = []
    for sec in page.split('elasticsearch__result')[1:]:       # one search result = one event
        m = re.search(r'href="(/veranstaltung/es_detail/[^"]+)"', sec)
        if not m:
            continue
        place = re.search(r'teaser__date-group--right"[^>]*>\s*<span>([^<]+)</span>', sec)
        if place and place.group(1).strip() == "Berlin" and "abgesagt" not in sec.lower() and m.group(1) not in [p for p, _ in paths]:
            g = lambda cls: (re.search(rf'class="{cls}"[^>]*>([^<]*)<', sec) or [None, ""])[1].strip()
            tm = re.search(r"<span>(\d{1,2}:\d{2}) Uhr</span>", sec)
            paths.append((m.group(1), {"title": _html.unescape(g("teaser__title-text")), "day": g("teaser__date-day"),
                                       "month": g("teaser__date-month"), "year": g("teaser__date-year"),
                                       "time": tm.group(1) if tm else None,
                                       "about": _html.unescape(re.sub(r"<[^>]+>", " ", (re.search(r'class="teaser__text"[^>]*>(.*?)</p>', sec, re.S) or [None, ""])[1])).strip()}))
    out: list[Event] = []
    with ThreadPoolExecutor(6) as ex:
        for evs in ex.map(lambda pt: _rls_one(pt[0], now, horizon, pt[1]), paths):
            out.extend(evs)
    return out


# ---------------------------------------------------------------- Böll
_BOELL = "https://calendar.boell.de/de"


def _boell_one(url: str, title: str, start, end, kind: str, sub: str) -> Event:
    venue = None
    try:
        a = _ADDR.search(_text(_get(url).decode("utf-8", "ignore")))
        venue = a.group(1).strip() if a else None
    except Exception:
        pass
    from .base import to_iso
    return Event(date_source="page", title=title, start=to_iso(start), end=to_iso(end) if end else None,
                 venue=venue, source="cal:Heinrich-Böll-Stiftung", url=url, category="talk", is_free=None,
                 price=None, price_value=None, description=" – ".join(x for x in (kind, sub) if x) or None,
                 recurring=False, recurrence=None)


def _boell(now, horizon, max_pages: int = 6) -> list[Event]:
    rows = []
    for n in range(max_pages):
        try:
            page = _get(_BOELL + (f"?page={n}" if n else "")).decode("utf-8", "ignore")
        except Exception as exc:
            print(f"  ! Böll list page {n} failed: {exc}")
            break
        found = 0
        for row in page.split('class="views-row event-view"')[1:]:
            found += 1
            city = re.search(r'field--name-field-event-city[^>]*>\s*([^<]+?)\s*<', row)
            link = re.search(r'href="(https://calendar\.boell\.de/de/event/[^"]+)"', row)
            ts = re.search(r'data-start="(\d+)"\s+data-end="(\d+)"', row)
            if not (city and link and ts) or city.group(1).strip() != "Berlin":
                continue
            kind = _html.unescape((re.search(r'field--event_type">\s*([^<]+?)\s*<', row) or [None, ""])[1])
            if re.search(r"online|webinar|digital", kind, re.I):
                continue
            title = _html.unescape(re.sub(r"<[^>]+>", "", (re.search(r'class="event--title">(.*?)</h2>', row, re.S) or [None, ""])[1])).strip()
            sub = _html.unescape((re.search(r'field--subtitle">\s*([^<]+?)\s*<', row) or [None, ""])[1])
            start = datetime.fromtimestamp(int(ts.group(1)), _BERLIN)
            end = datetime.fromtimestamp(int(ts.group(2)), _BERLIN)
            if (end - start).days >= 1:
                end = None                        # several days: show the start only
            if now - timedelta(hours=6) <= start <= horizon:
                rows.append((link.group(1), title, start, end, kind, sub))
        if not found:
            break
    seen, uniq = set(), []
    for r in rows:
        if r[0] + str(r[2]) not in seen:
            seen.add(r[0] + str(r[2]))
            uniq.append(r)
    with ThreadPoolExecutor(6) as ex:
        return list(ex.map(lambda r: _boell_one(*r), uniq))


def fetch(horizon_days: int = 45) -> list[Event]:
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=horizon_days)
    out: list[Event] = []
    for label, fn in (("FES", _fes), ("RLS", _rls), ("Böll", _boell)):
        try:
            evs = fn(now, horizon)
            print(f"  {label}: {len(evs)} Berlin events")
            out.extend(evs)
        except Exception as exc:
            print(f"  ! {label} failed: {exc}")
    return out

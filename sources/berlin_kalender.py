"""German practice from the Berlin state calendar (Kalender des Landes Berlin).

berlin.de/land/kalender collects the events of the public libraries, the
Volkshochschulen and the district offices. Their Sprachcafés and conversation
groups ("SprachRaum", "Dialog in Deutsch", "Kieztreff International" …) are
not on any other source we read.

  • one RSS per keyword lists up to 100 upcoming dates, soonest first;
    each item carries the series id, the date and the start time;
  • each series' own page (fetched once per series) gives the place, the
    full description and whether it is free.

Library, VHS and neighbourhood-centre events are free unless their page names
a price (the same rule the directory applies to libraries and community centres); a stated price is kept and the
free-only filter drops it. A failing request returns [] and never sinks a run.
"""
from __future__ import annotations

import html as _html
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from zoneinfo import ZoneInfo

from .base import Event, detect_price, looks_free

_BERLIN = ZoneInfo("Europe/Berlin")
_UA = {"User-Agent": "Mozilla/5.0 (berlin_today; free-events list)"}
_RSS = "https://www.berlin.de/land/kalender/?rss&ls=0&c=22&stichwort={kw}"
_DETAIL = "https://www.berlin.de/land/kalender/index.php?detail={id}&c=22"
SOURCE = "web:Berlin libraries & VHS (berlin.de)"

KEYWORDS = ["Sprachcafé", "Sprach-Café", "SprachRaum", "Dialog in Deutsch",
            "Deutsch sprechen", "Deutsch üben", "Kieztreff International"]

# A keyword can also hit things that are not German practice (a literacy course,
# an English book club). Keep only series whose title or text says what we want.
_WANT = re.compile(r"sprach\s?-?caf|sprachraum|dialog in deutsch|deutsch (sprechen|üben)|"
                   r"speaking german|kieztreff international", re.I)
_SKIP = re.compile(r"alphabetisierung|book club|buchclub|für kinder|kita|hausaufgaben", re.I)

# Weekly series are entered once and repeat automatically, so they also list
# Christmas Eve, New Year's Eve and the public holidays, when Berlin's public
# libraries and district offices are closed. Those dates are not real sessions.
_CLOSED = {"12-24", "12-25", "12-26", "12-31", "01-01"}


def _get(url: str, timeout: int = 40) -> str:
    """One request at a time with a pause: berlin.de answers bursts with 429."""
    last = None
    for wait in (0, 8, 20):
        time.sleep(wait or 1.2)
        try:
            raw = urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=timeout).read()
            return raw.decode("utf-8", "ignore")
        except Exception as exc:
            last = exc
    raise last


def _text(fragment: str) -> str:
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", fragment, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " | ", t)
    return re.sub(r"(\|\s*)+", "| ", re.sub(r"\s+", " ", _html.unescape(t)))


def _cdata(tag: str, item: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{tag}>", item, re.S)
    return _html.unescape(m.group(1)).strip() if m else ""


def _items(kw: str) -> list[dict]:
    try:
        xml = _get(_RSS.format(kw=urllib.parse.quote(kw)))
    except Exception as exc:
        print(f"  ! berlin.de calendar '{kw}' failed: {exc}")
        return []
    out = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        g = re.search(r"baevents:event:(\d+):(\d{4}-\d\d-\d\d):(\d\d)-(\d\d)", it)
        if not g:
            continue
        title = _cdata("title", it)
        span = re.search(r"\((\d\d\.\d\d\.\d{4}) (\d\d:\d\d)(?:\s*-\s*(\d\d:\d\d))? Uhr\)\s*$", title)
        out.append({"id": g.group(1), "day": g.group(2), "start": f"{g.group(3)}:{g.group(4)}",
                    "end": span.group(3) if span else None,
                    "title": re.sub(r"\s*\(\d\d\.\d\d\.\d{4}[^)]*\)\s*$", "", title).strip(),
                    "about": _cdata("description", it), "caption": _cdata("media:title", it)})
    return out


def _detail(sid: str) -> dict:
    try:
        page = _text(_get(_DETAIL.format(id=sid)))
    except Exception as exc:
        print(f"  ! berlin.de calendar detail {sid} failed: {exc}")
        return {}
    m = re.search(r"\| Veranstaltungsort \| ([^|]+)\| ([^|]+)\| (\d{5}) Berlin", page)
    venue = f"{m.group(1).strip()}, {m.group(2).strip()}, {m.group(3)} Berlin" if m else None
    org = re.search(r"\| Veranstalter \| ([^|]+)\|", page)
    i = page.find("Barrierefreiheitserklärung des Veranstaltungskalenders")
    j = page.find("| Kategorien:", i)
    body = page[i:j] if i >= 0 and j > i else ""
    return {"venue": venue, "organiser": org.group(1).strip() if org else "", "body": body}


def fetch(horizon_days: int = 60) -> list[Event]:
    lists = [_items(kw) for kw in KEYWORDS]
    series: dict[str, list[dict]] = {}
    for lst in lists:
        for it in lst:
            series.setdefault(it["id"], [])
            if not any(x["day"] == it["day"] and x["start"] == it["start"] for x in series[it["id"]]):
                series[it["id"]].append(it)
    keep = {sid: its for sid, its in series.items()
            if _WANT.search(its[0]["title"] + " " + its[0]["about"])
            and not _SKIP.search(its[0]["title"])}
    details = {sid: _detail(sid) for sid in keep}

    now = datetime.now(_BERLIN)
    last_day = now + timedelta(days=horizon_days)
    events: list[Event] = []
    for sid, its in keep.items():
        d = details.get(sid) or {}
        if not d.get("venue"):
            continue                                   # no place, no listing
        text = " ".join([its[0]["about"], its[0]["caption"], d.get("body", "")])
        disp, val = detect_price(text)
        if looks_free(text):
            free, price, pval = True, None, None
        elif val:
            free, price, pval = False, disp, val
        elif re.search(r"bibliothek|volkshochschule|\bvhs\b|stadtteilzentrum|nachbarschafts|familienzentrum", d["venue"] + " " + d["organiser"], re.I):
            free, price, pval = True, None, None
        else:
            free, price, pval = None, None, None
        for it in its:
            start = datetime.fromisoformat(f"{it['day']}T{it['start']}:00").replace(tzinfo=_BERLIN)
            if not (now - timedelta(hours=3) <= start <= last_day):
                continue
            if it["day"][5:] in _CLOSED:
                continue        # series dates are generated; libraries are shut these days
            end = None
            if it["end"]:
                end = datetime.fromisoformat(f"{it['day']}T{it['end']}:00").replace(tzinfo=_BERLIN).isoformat()
            events.append(Event(
                title=it["title"], start=start.isoformat(), end=end, source=SOURCE,
                url=_DETAIL.format(id=sid), venue=d["venue"], category="community",
                is_free=free, price=price, price_value=pval,
                description=(it["about"] or d.get("body", ""))[:600] or None,
                date_source="ical"))
    print(f"  ✓ berlin.de calendar: {len(keep)} German-practice series, {len(events)} dates")
    return events

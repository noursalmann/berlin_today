#!/usr/bin/env python3
"""Collect Berlin events + directory buckets into docs/data.json.

Each source runs in its own try/except, so one broken feed logs a warning and
the rest still produce a full file. Run locally with `python aggregate.py`; in
production it runs on a schedule via .github/workflows/update.yml.

Output (docs/data.json):
  events        — dated events from every iCal/RSS feed (recurring flag + per-
                  event link preserved). Filtered to free / <=max_price / unknown.
  always_free   — venues you can visit any time for no ticket (own tab).
  manual_check  — sources we can't auto-ingest: no feed, or bot-walled/parked
                  /broken (the hand-check worklist).

Feeds are derived from directory.json once the verification file is imported;
until then we fall back to the feeds listed in config.yaml, plus the local
manual.ics / sample.ics, so the pipeline keeps working.
"""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
from pathlib import Path
import json
import re
import sys
from collections import Counter
import yaml

import socket
socket.setdefaulttimeout(45)  # one slow/hanging feed must not stall a 122-feed run
try:                          # GitHub runners have no IPv6 route; some hosts (api.lu.ma)
    import urllib3.util.connection as _u3c   # answer IPv6 first -> "Network is unreachable"
    _u3c.HAS_IPV6 = False
except Exception:
    pass

from sources.base import Event, dedupe, berlin_status, berlin_district
from sources import (resident_advisor, ics_feeds, rss_feeds, html_scrapers,
                     directory_feed, price_probe, site_extract, verify,
                     gratis_in_berlin, classify, her_sites, describe,
                     foundation_events, berlin_kalender, jem_centres, radar)
from sources.translate import translate_events

ROOT = Path(__file__).parent
OUT = ROOT / "docs" / "data.json"


def load_config() -> dict:
    with open(ROOT / "config.yaml", "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def resolve_feeds(cfg: dict, directory: list[dict]) -> tuple[list[dict], list[dict]]:
    """Merge config feeds with directory-derived feeds.

    - iCal: keep config's local files (manual.ics / sample.ics) always, and add
      any real .ics feeds discovered in the directory.
    - RSS: use the directory's full set once imported; otherwise the config list.
    """
    dir_ics, dir_rss = directory_feed.build_feeds(directory)
    cfg_ics = cfg.get("ics_feeds", []) or []
    cfg_rss = cfg.get("rss_feeds", []) or []
    ics = cfg_ics + dir_ics
    rss = dir_rss if dir_rss else cfg_rss
    return ics, rss


def collect(cfg: dict, ics_list: list[dict], rss_list: list[dict],
            directory: list[dict] | None = None) -> list[Event]:
    horizon = int(cfg.get("horizon_days", 45))
    events: list[Event] = []

    ra_cfg = cfg.get("resident_advisor", {}) or {}
    if ra_cfg.get("enabled"):
        events += _run("Resident Advisor", lambda: resident_advisor.fetch(
            area_id=int(ra_cfg.get("area_id", 34)), horizon_days=horizon))

    events += _run("iCal feeds", lambda: ics_feeds.fetch(ics_list, horizon_days=horizon))
    events += _run("RSS feeds", lambda: rss_feeds.fetch(rss_list, horizon_days=horizon))

    if (cfg.get("html_scrapers", {}) or {}).get("enabled"):
        events += _run("HTML scrapers", lambda: html_scrapers.fetch(horizon_days=horizon))

    # gratis-in-berlin.de: a curated, day-scoped index of free Berlin events.
    # Its pages are organised by date, so the date is authoritative.
    if cfg.get("gratis_in_berlin", True):
        events += _run("gratis-in-berlin", lambda: gratis_in_berlin.fetch(
            horizon_days=horizon,
            max_days=int(cfg.get("gib_days", 45))))

    # Places on Nour's own list with a simple page but no feed (knoise film
    # nights, Philharmonie lunch concerts): read with small dedicated readers.
    if cfg.get("her_sites", True):
        events += _run("her own places", her_sites.fetch)
    if cfg.get("foundation_events", True):
        events += _run("foundations (FES, RLS)", lambda: foundation_events.fetch(horizon))
    # Sprachcafés and German conversation groups of the public libraries and VHS,
    # from the Berlin state calendar (no other source carries them).
    if cfg.get("berlin_kalender", True):
        events += _run("libraries & VHS German practice", lambda: berlin_kalender.fetch(horizon))
    if cfg.get("jem_centres", True):
        events += _run("neighbourhood centres (shared event plugin)", lambda: jem_centres.fetch(horizon))
    if cfg.get("radar", True):
        events += _run("Radar (self-organised spaces)", lambda: radar.fetch(horizon))

    # Sites with no feed at all (the old "manual check" list): discover their
    # programme page and extract events from the HTML.
    if cfg.get("site_extract", True) and directory:
        events += _run("site extraction", lambda: site_extract.fetch(
            directory, cfg, directory_feed.group_category, directory_feed.group_free))

    return events


def _run(label: str, fn) -> list[Event]:
    try:
        got = fn()
        print(f"  ✓ {label}: {len(got)} events")
        return got
    except Exception as exc:
        print(f"  ! {label} skipped ({type(exc).__name__}: {exc})")
        return []


def _expected_sources(cfg: dict, ics_list: list[dict], rss_list: list[dict]) -> list[str]:
    """All source labels tried this run — so the page can show 0-count feeds."""
    labels = []
    if (cfg.get("resident_advisor", {}) or {}).get("enabled"):
        labels.append("Resident Advisor")
    for f in ics_list:
        labels.append(f"cal:{f.get('name', 'calendar')}")
    for f in rss_list:
        labels.append(f"rss:{f.get('name', 'feed')}")
    return labels


_RANGE = re.compile(r"€\s*(\d+(?:[.,]\d+)?)\s*[–-]\s*(\d+(?:[.,]\d+)?)")


_DONATION = re.compile(r"donat|spende|soli|pay what|pwyw|hutkasse|hut geht|beitrag|contribution", re.I)


def _free_only(e) -> bool:
    """Free entry only (her rule, 9 Dec 2026): no donation-based events, nothing
    that costs anything at all, and nothing whose price we don't know."""
    if e.is_free is not True:
        return False
    label = e.price or ""
    if _DONATION.search(label) and not re.search(r"^free\b.*\bdonations? welcome$", label, re.I):
        return False          # "Donation", "suggested donation €10" … out; "Free — donation welcome" stays
    return not (e.price_value or 0) > 0


def _within_budget(e, max_price: float) -> bool:
    """Keep free / cheap / unknown-price events; drop >max_price and known-paid-no-amount.

    A price *range* must fit entirely under the cap. "€2–20" means the event can
    cost €20, so it is not a ≤€5 event — publishing it on the low end would be
    "from €2" pricing, which we don't do."""
    m = _RANGE.search(e.price or "")
    if m:
        try:
            return float(m.group(2).replace(",", ".")) <= max_price
        except ValueError:
            return False
    if e.price_value is not None:
        return e.price_value <= max_price
    if e.is_free is True:
        return True
    if e.is_free is False:
        return False
    return True


# Online-only events: the title says so, the "venue" is a link / Zoom / online,
# or the description says it happens online. "Book online", "articles online"
# etc. don't count — only wording about where the event itself takes place.
_ONLINE_TITLE = re.compile(
    r"\bwebinars?\b|\bonline\b|\bzoom\b|\bvirtual\b(?! reality)|\bvirtuell(?!e realität)|\bdigital(e|es)? (talk|lecture|reading|"
    r"event|veranstaltung|lesung|vortrag|führung|tour)\b|from home\b|von zu hause|\bvia teams\b|"
    r"\bgoogle meet\b|\bonline-", re.I)
_ONLINE_VENUE = re.compile(r"^\s*(online|zoom|virtual|virtuell|digital|internet|web)\b|https?://|"
                           r"\bzoom\b|google meet|\bteams\b|livestream only", re.I)
_ONLINE_TEXT = re.compile(
    r"\b(on|via|over|per|über|auf) (zoom|google meet|ms teams|microsoft teams|teams|jitsi|discord|webex)\b|"
    r"\bwebinar\b|\bonline[- ](event|only|meeting|session|talk|lecture|course|class|workshop|"
    r"conversation|book club|reading|seminar|veranstaltung|vortrag|lesung|kurs|treffen)\b|"
    r"\b(held|takes place|happens|runs|stattfindet|findet) online\b|\bonline statt\b|"
    r"\bjoin from home\b|\bvon zu hause\b", re.I)
_ON_SITE = re.compile(r"\bhybrid\b|\bon site\b|\bon-site\b|\bin person\b|\bin-person\b|\bvor ort\b|"
                      r"\bpräsenz", re.I)


def _online_only(e) -> bool:
    titles = " ".join(filter(None, [e.title, getattr(e, "title_orig", None)]))
    text = " ".join(filter(None, [getattr(e, "summary", None), e.description]))
    if _ON_SITE.search(text) or _ON_SITE.search(titles):
        return False
    return bool(_ONLINE_TITLE.search(titles) or _ONLINE_VENUE.search(e.venue or "")
                or _ONLINE_TEXT.search(text))


def _upcoming(e, now, window_days: int) -> bool:
    """Keep an event only if it is really happening soon.

    One-off events must fall in [now - grace, now + window]; this drops the huge
    tail of RSS *publish dates* from old blog posts. Genuine recurring standing
    offers (an iCal repeat rule, or text like "every Wednesday") are kept
    regardless of their often-arbitrary post date, since they show dateless in
    the regulars section."""
    # Recurring events carry the *next* occurrence computed from their RRULE, so
    # they are date-checked like everything else. Nothing bypasses this.
    try:
        dt = datetime.fromisoformat(e.start)
    except (ValueError, TypeError):
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now - timedelta(hours=18)) <= dt <= (now + timedelta(days=window_days))


_LANG_TITLE = re.compile(r"sprach|deutsch|german|tandem|language|konversation|conversation|"
                         r"dialog in deutsch|kieztreff international", re.I)


_PAUSE = re.compile(r"\bpause\s*(?:vom\s*)?(\d{1,2})\.(?:\s*(\d{1,2})\.)?\s*(?:-|–|bis)\s*"
                    r"(\d{1,2})\.\s*(\d{1,2})\.?", re.I)


def _paused(e: Event) -> bool:
    """True when the organiser's own title says the series is on a break that
    day, e.g. "Sprachcafé Deutsch (Pause 17.-31.12.)"."""
    for text in (e.title, getattr(e, "title_orig", None)):
        m = _PAUSE.search(text or "")
        if not m:
            continue
        try:
            day = datetime.fromisoformat(e.start).date()
            d1, m1, d2, m2 = int(m.group(1)), int(m.group(2) or m.group(4)), int(m.group(3)), int(m.group(4))
            y1 = day.year if not (m1 == 12 and day.month == 1) else day.year - 1
            first = datetime(y1, m1, d1).date()
            last = datetime(y1 + (1 if m2 < m1 else 0), m2, d2).date()
        except (ValueError, TypeError):
            continue
        if first <= day <= last:
            return True
    return False


_GENERIC_WORDS = {"sprachcafé", "sprachcafe", "sprachcaf", "sprach", "sprachtreff", "language", "languages", "café", "cafe", "language", "deutsch", "german",
                  "berlin", "gemeinsam", "sprechen", "speaking", "together", "learn", "lernen", "practise",
                  "practice", "üben", "offenes", "offener", "open", "alle", "everyone", "für", "with", "mit",
                  "frauen", "women", "treff", "deutsche", "sprache"}


def _same_place(a: str, b: str) -> bool:
    """Same street and number, allowing one typo in the street ("Lütowstr. 28")."""
    if a == b:
        return True
    na, nb = re.search(r"\d+$", a), re.search(r"\d+$", b)
    if not (na and nb and na.group() == nb.group()):
        return False
    sa, sb = a[:na.start()], b[:nb.start()]
    if min(len(sa), len(sb)) >= 6 and (sa.endswith(sb) or sb.endswith(sa)):
        return True                     # "bierhausackerstr" = "ackerstr" + the venue's name
    if abs(len(sa) - len(sb)) > 1 or min(len(sa), len(sb)) < 6:
        return False
    from difflib import SequenceMatcher
    return SequenceMatcher(None, sa, sb).ratio() >= 0.9


def _merge_same_session(events: list[Event]) -> list[Event]:
    """One entry per German-practice session.

    The same Sprachcafé often reaches us from two or three sources (the
    Sprachcafé directory, gratis-in-berlin, the library calendar, Meetup) under
    slightly different titles and sometimes with start times half an hour
    apart. Limited to German-practice titles:
      • same day + same street and number + starts within an hour = same session;
      • a copy with no place at all is the same session as one at the same
        minute whose title shares a distinctive word ("Prenzlauer", "SprachRaum").
    The record with a real place and the most detail is kept."""
    from sources.classify import _place, has_place

    def start(e):
        try:
            return datetime.fromisoformat(e.start).astimezone(timezone.utc)
        except ValueError:
            return None

    def score(e):
        return (0 if e.source.startswith("gib:") else 2) + _richness_of(e)

    def words(e):
        t = re.findall(r"[a-zß\u00e0-\u00ff]{5,}", (e.title or "").lower())
        return {w for w in t if w not in _GENERIC_WORDS}

    lang = [e for e in events if _LANG_TITLE.search(e.title or "") and start(e)]
    rest = [e for e in events if not (_LANG_TITLE.search(e.title or "") and start(e))]
    placed = [e for e in lang if has_place(e.venue)]
    unplaced = [e for e in lang if not has_place(e.venue)]

    kept: list[Event] = []
    for e in sorted(placed, key=lambda x: (-score(x), start(x))):
        twin = next((k for k in kept if _same_place(_place(k.venue), _place(e.venue))
                     and start(k).date() == start(e).date()
                     and abs((start(k) - start(e)).total_seconds()) <= 3600), None)
        if twin is None:
            kept.append(e)
    for e in unplaced:
        if not any(start(k) == start(e) and words(k) & words(e) for k in kept):
            kept.append(e)
    return rest + kept


def _merge_same_link(events: list[Event]) -> list[Event]:
    """One entry per event page and start time: the same Meetup event reaches us
    from its group calendar and from a listing, with the time written in another
    time zone and the address spelt differently. A link to a homepage is not
    specific enough, so those are left alone."""
    from urllib.parse import urlparse

    def key(e):
        u = urlparse(e.url or "")
        path = u.path.strip("/")
        if not path or not u.netloc:
            return None
        try:
            t = datetime.fromisoformat(e.start.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (ValueError, AttributeError):
            return None
        return (u.netloc.lower().removeprefix("www."), path.lower(), u.query, t)

    def words(e):
        return set(re.findall(r"[a-zß\u00e0-\u00ff]{5,}", (e.title or "").lower())) - _GENERIC_WORDS

    groups: dict = {}
    out: list[Event] = []
    for e in events:
        k = key(e)
        if k is None:
            out.append(e)
            continue
        kept = groups.setdefault(k, [])
        twin = next((i for i, x in enumerate(kept) if words(x) & words(e)), None)
        if twin is None:
            kept.append(e)                       # same page and time, but another event
        elif _richness_of(e) > _richness_of(kept[twin]):
            kept[twin] = e
    return out + [e for kept in groups.values() for e in kept]


def _richness_of(e: Event) -> int:
    return sum(bool(x) for x in (e.url, e.venue, e.image, e.description, e.price))


def _collapse_repeats(events: list[Event]) -> list[Event]:
    """One card per real event series.

    A weekly repair café legitimately occurs 28 times in the window, but listing
    it 28 times buries everything else. Group identical title+venue and, when a
    series is long enough to be a pattern, keep a single entry describing the
    cadence instead of every instance."""
    groups: dict[tuple, list[Event]] = {}
    for e in events:
        key = (re.sub(r"\s+", " ", (e.title or "").strip().lower()),
               re.sub(r"\s+", " ", (e.venue or "").strip().lower())[:60])
        groups.setdefault(key, []).append(e)

    out: list[Event] = []
    for evs in groups.values():
        if len(evs) < 3:
            out.extend(evs)
            continue
        evs.sort(key=lambda e: e.start)
        try:
            days = [datetime.fromisoformat(e.start).date() for e in evs]
        except ValueError:
            out.extend(evs)
            continue
        gaps = [(days[i + 1] - days[i]).days for i in range(len(days) - 1)]
        first = evs[0]
        if first.recurrence and first.recurrence.startswith("Every "):
            # the source already states the rule ("Every 2nd Monday of the month")
            first.recurring = True
            first.recurrence = f"{first.recurrence} — next on {days[0].strftime('%d %b')}"
            first.dates = sorted({d.isoformat() for d in days})
            out.append(first)
            continue
        if all(g == 1 for g in gaps):                     # a continuous run (exhibition)
            first.recurrence = f"Every day until {days[-1].strftime('%d %b')}"
            out.append(first)
            continue
        common = Counter(g for g in gaps if g > 0).most_common(1)
        common = common[0][0] if common else 0
        label = {7: "Every week", 14: "Every 2 weeks"}.get(common)
        if label is None and 28 <= common <= 31:
            label = "Every month"
        if label is None and len(evs) >= 5:
            # Many series run on a fixed set of weekdays (a repair café open
            # Wed-Sat), so the gaps alternate 1,1,1,3 and match no single period.
            # Describe them by their weekdays instead of listing every instance.
            dows = sorted({d.weekday() for d in days})
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            if len(dows) <= 4:
                label = "Every " + ", ".join(names[i] for i in dows)
            else:
                label = f"{len(evs)} dates coming up"
        if label is None:
            out.extend(evs)                                # irregular -> keep as-is
            continue
        first.recurring = True
        first.dates = sorted({d.isoformat() for d in days})   # so a monthly series shows only on its days
        nxt = days[0].strftime("%d %b")
        first.recurrence = (f"{label} — next on {nxt} ({len(evs)} more dates)"
                            if not label.endswith("dates coming up")
                            else f"{label} — next on {nxt}")
        out.append(first)
    return out


def main() -> int:
    print("Collecting Berlin events…")
    cfg = load_config()
    directory = directory_feed.load_directory()
    max_price = float(cfg.get("max_price", 5))

    ics_list, rss_list = resolve_feeds(cfg, directory)
    events = collect(cfg, ics_list, rss_list, directory)
    events = dedupe(events)
    # The Philharmonie's own dates (sources/her_sites.py) replace gratis-in-berlin's
    # copy of the same weekly series, whose text is out of date ("get a seat").
    if any(e.source == "web:Philharmonie lunch concerts" for e in events):
        events = [e for e in events if not (e.source.startswith("gib:")
                  and (e.title or "").lower().startswith("philharmonie lunchkonzert"))]
    events = [e for e in events if e.start]
    # An RSS publish timestamp is not an event time. Read the real datetime off
    # each event's own page; anything we cannot verify is dropped below.
    if cfg.get("gratis_in_berlin", True):
        _run("gratis-in-berlin detail", lambda: gratis_in_berlin.enrich(
            events, budget=int(cfg.get("gib_detail_budget", 250))) and [])
    vstats = (verify.resolve_many(events, budget=int(cfg.get("verify_budget_per_run", 250)))
              if cfg.get("verify_dates", True) else {})
    before_verify = len(events)
    events = [e for e in events if e.date_source != "publish"]
    # Defence in depth: a page-scraped start of exactly 00:00 means no time was
    # really found (older cache entries predate the stricter rule in verify.py).
    events = [e for e in events
              if not (e.date_source == "page" and e.start[11:16] == "00:00")]
    # A day-page all-day entry is genuinely all-day, not a fabricated midnight.
    unverified = before_verify - len(events)
    before_geo = len(events)
    # Some feeds are nationwide directories (repair cafés, clothes swaps) that
    # happen to include Berlin. For those, "not provably elsewhere" is not good
    # enough — an event must positively resolve to Berlin. Detect them from the
    # data rather than hard-coding names: if a source carries events with
    # non-Berlin postcodes, it is national.
    _status = {id(e): berlin_status(e.venue, e.title, e.area) for e in events}
    per_source: dict[str, list[str]] = {}
    for e in events:
        per_source.setdefault(e.source, []).append(_status[id(e)])
    national = {src for src, sts in per_source.items()
                if sum(s == "other" for s in sts) >= max(2, 0.05 * len(sts))}
    def _in_berlin(e) -> bool:
        st = _status[id(e)]
        if st == "other":
            return False
        if st == "unknown" and e.source in national:
            return False              # national feed + no Berlin evidence -> drop
        return True
    events = [e for e in events if _in_berlin(e)]
    non_berlin = before_geo - len(events)
    now = datetime.now(timezone.utc)
    window_days = int(cfg.get("horizon_days", 60))
    before_win = len(events)
    events = [e for e in events if _upcoming(e, now, window_days)]
    stale = before_win - len(events)
    # Resolve unknown-price events by reading their page, then keep only events we
    # can confirm are free or cheap — no "check price" left in the list.
    pstats = price_probe.resolve_prices(events) if cfg.get("price_probe", True) else {}
    before = len(events)
    if cfg.get("free_only", True):
        events = [e for e in events if _free_only(e)]                   # free entry only, no donations
    else:
        events = [e for e in events if _within_budget(e, max_price)]  # drops >max / ticketed-no-price
    # drops still-unknown price — except places on her own list whose page simply
    # never states a price: those stay, and the card says "not listed".
    events = [e for e in events if e.is_free is not None or getattr(e, "price_unlisted", False)]
    dropped = before - len(events)
    for e in events:                       # tag each event with its Bezirk
        if not e.area:
            e.area = berlin_district(e.venue or "", e.title or "")
    events = [e for e in events if not _paused(e)]
    before_same = len(events)
    events = _merge_same_link(events)
    events = _merge_same_session(events)
    same_session = before_same - len(events)
    print(f"  merged {same_session} duplicate German-practice sessions")
    before_collapse = len(events)
    events = _collapse_repeats(events)
    collapsed = before_collapse - len(events)

    # Make every surviving event understandable: English title, what kind of
    # thing it is, who it is for, one plain line. Runs last so the model only
    # ever sees events that will actually be published.
    # Events that arrived with no description get their own page's summary, so
    # the labeller can say what they are ("Adenauer on the Cloud" -> cartoons).
    if cfg.get("describe", True):
        try:
            describe.fill(events, budget=int(cfg.get("describe_budget_per_run", 80)))
        except Exception as exc:
            print(f"  ! descriptions skipped ({type(exc).__name__}: {exc})")
    cstats = classify.classify_events(events, cfg)
    before_notice = len(events)
    events = [e for e in events if e.kind != "notice"       # job ads, notices: not events
              and not getattr(e, "out_of_season", False)]    # "May–October only" listings in winter
    notices = before_notice - len(events)
    # Not for her, so not on the site at all (her decision, Dec 2026): events for
    # kids/families, for older people, for one specific group, and advice & support.
    # German-learning events aimed at newcomers are kept: they are for her.
    before_aud = len(events)
    events = [e for e in events
              if e.kind != "support"
              and e.audience not in ("kids", "seniors")
              and not (e.audience == "group" and e.kind != "german")]
    not_for_her = before_aud - len(events)
    # On-site only (her decision, Dec 2026): no webinars, Zoom talks, online clubs.
    # An event that is on site AND streamed ("hybrid", "on site, also streamed") stays.
    before_online = len(events)
    events = [e for e in events if not _online_only(e)]
    online_only = before_online - len(events)
    events = translate_events(events, enabled=cfg.get("translate", True),
                              budget=int(cfg.get("translate_budget_per_run", 400)))
    events.sort(key=lambda e: e.start)

    counts = Counter(e.source for e in events)
    sources = {label: counts.get(label, 0)
               for label in _expected_sources(cfg, ics_list, rss_list)}

    always_free = directory_feed.build_always_free(directory)
    # + the curated list of free places (museums, galleries, parks, churches…)
    # built by tools/build_free_places.py from OpenStreetMap and checked by hand.
    fp = ROOT / "free_places.json"
    if fp.exists():
        have = {p["name"].lower() for p in always_free}
        for p in json.loads(fp.read_text("utf-8")):
            if p["name"].lower() not in have:
                have.add(p["name"].lower())
                always_free.append(p)
        always_free.sort(key=lambda x: x["name"].lower())
    manual_check = directory_feed.build_manual_check(directory)
    # A site that now yields events is no longer a "manual check" — drop it from
    # that list so it shrinks as extraction coverage grows.
    covered = {e.source.split(":", 1)[1] for e in events if e.source.startswith("web:")}
    manual_check = [m for m in manual_check if m.get("name") not in covered]

    n_rec = sum(1 for e in events if e.recurring)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(events),
        "counts": {
            "events": len(events),
            "recurring": n_rec,
            "oneoff": len(events) - n_rec,
            "always_free": len(always_free),
            "manual_check": len(manual_check),
        },
        "sources": sources,
        "events": [e.to_dict() for e in events],
        "always_free": always_free,
        "manual_check": manual_check,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Wrote {len(events)} events ({n_rec} recurring, {len(events)-n_rec} one-off), "
          f"{len(always_free)} always-free, {len(manual_check)} manual-check "
          f"→ {OUT.relative_to(ROOT)}  [dropped {dropped} paid/unknown, {non_berlin} non-Berlin, {stale} past/undated, {notices} not-events, {not_for_her} kids/older people/specific groups/advice, {online_only} online-only; price-probe: {pstats.get('freed',0)} freed / {pstats.get('ticketed',0)+pstats.get('unresolved',0)} dropped of {pstats.get('checked',0)}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Resolve unknown-price events by reading their own event page.

Events that arrive with is_free=None (the feed gave no price signal) get their
page fetched and scanned for free / donation / price / ticketed wording. The
aggregator then keeps only events it can confirm are free or cheap — so the
final list never shows "check price".

Results are cached by URL (docs/.price_cache.json) and the cache is committed by
the workflow, so pages aren't re-fetched every run.
"""
from __future__ import annotations
import json
import re
import ssl
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import urllib.request

from .base import looks_free, looks_donation, detect_price, _FREE_STRONG

_CACHE = Path(__file__).resolve().parent.parent / "docs" / ".price_cache.json"
_CACHE_V = 3           # bump to re-check every page after a logic fix
_TICKET = re.compile(
    r"\b(tickets?|vorverkauf|vvk\b|abendkasse|karten|admission|eintrittskarten|"
    r"eintritt:? ?\d|ausverkauft|sold out)\b", re.I)
_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE


def _load() -> dict:
    try:
        cache = json.loads(_CACHE.read_text("utf-8"))
    except Exception:
        cache = {}
    if cache.get("_v") != _CACHE_V:          # old answers came from looser rules
        cache = {"_v": _CACHE_V}
    return cache


def _save(cache: dict) -> None:
    try:
        _CACHE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE.write_text(json.dumps(cache, ensure_ascii=False), "utf-8")
    except Exception:
        pass


# Machine-readable "this is free" that event platforms put in their page data
# (Luma: "ticket_info":{"price":null,"is_free":true}; schema.org: isAccessibleForFree).
_STRUCT_FREE = re.compile(r'"ticket_info"\s*:\s*\{[^{}]*"is_free"\s*:\s*true'
                          r'|"isAccessibleForFree"\s*:\s*(?:true|"true")', re.I)
_STRUCT_PAID = re.compile(r'"ticket_info"\s*:\s*\{[^{}]*"is_free"\s*:\s*false', re.I)
FREE_MARK = "\u2063structured-free\u2063"
PAID_MARK = "\u2063structured-paid\u2063"


def _fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; berlin-events/1.0)"})
    return urllib.request.urlopen(req, timeout=12, context=_CTX).read().decode("utf-8", "ignore")


def _plain(html: str) -> str:
    t = re.sub(r"<[^>]+>", " ", html)
    for a, b in (("&nbsp;", " "), ("&euro;", "€"), ("&#8364;", "€"), ("&amp;", "&"), ("&#8211;", "–")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


# The event's own price field: event-calendar plugins put it in an element whose
# class says cost/price (The Events Calendar: "tribe-events-cost"), and most
# hand-made pages write "Eintritt: …" / "Preis: …" / "Tickets: …".
_PRICE_EL = re.compile(
    r"<(\w+)[^>]*class=\"[^\"]*(?:cost|price|preis|eintritt|ticket-?info|admission)[^\"]*\"[^>]*>(.*?)</\1>",
    re.I | re.S)
_PRICE_LABEL = re.compile(
    r"\b(eintritt|eintrittspreis|preis|preise|kosten|kostenbeitrag|teilnahmegebühr|gebühr|"
    r"price|prices|cost|admission|entry|tickets?)\s*:\s*([^|]{1,80}?)(?=\s{2,}|\s+[A-ZÄÖÜ][a-zäöü]+:|$|[|])",
    re.I)
# Menus, headers, footers, sidebars and forms are site-wide chrome (a "Spenden"
# link, a "free newsletter"), never about this event.
_CHROME = re.compile(r"<(nav|header|footer|aside|form)\b.*?</\1>", re.I | re.S)


def _snippet(s: str):
    """Classify a short price field's text ("Free / 50€" = free: the cheapest way in)."""
    if not s:
        return None
    if looks_free(s) or re.search(r"(^|\s)0\s?(€|eur)|€\s?0([.,]00)?\b", s, re.I):
        return {"is_free": True, "price": None, "price_value": None}
    disp, val = detect_price(s)
    if val is not None and val > 0:
        return {"is_free": False, "price": disp, "price_value": val}
    if looks_donation(s):
        return {"is_free": True, "price": "Donation", "price_value": None}
    return None


# A € amount in a Meetup description is an entry fee only when the sentence is
# about entry. "Card for orders over €10", "drinks from €4", "minimum spend" are
# about the bar, not about getting in (Sip Happens!, Dec 2026).
_FEE_WORDS = re.compile(r"\b(entry|entrance|admission|tickets?|fee|costs?|price|participation|per person|"
                        r"pro person)\b|eintritt|teilnahm|gebühr|kosten|kostet|beitrag", re.I)
_BAR_WORDS = re.compile(r"\b(order|orders|bestell\w*|drinks?|getränk\w*|food|essen|menu|speisekarte|"
                        r"card|karte|kartenzahlung|minimum spend|mindestverzehr|consum\w*|verzehr|"
                        r"cash only|pay(ment)?)\b", re.I)


def _entry_fee(desc: str):
    """(display, value) of an entry fee named in an organiser's text, else (None, None)."""
    for part in re.split(r"(?<=[.!?\n])\s+|\\n|\n|\s-\s", desc or ""):
        if "€" not in part and not re.search(r"\d\s*(eur|euro)\b", part, re.I):
            continue
        if _BAR_WORDS.search(part) and (not _FEE_WORDS.search(part) or looks_free(part)):
            continue
        if not _FEE_WORDS.search(part):
            continue
        disp, val = detect_price(part)
        if val is not None:
            return disp, val
    return None, None


def _meetup_objects(html: str):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return [], {}
    try:
        data = json.loads(m.group(1))
    except Exception:
        return [], {}
    events, venues = [], {}
    stack = [data]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if o.get("__typename") == "Event" and "feeSettings" in o:
                events.append(o)
            if o.get("__typename") == "Venue" and o.get("id"):
                venues[str(o["id"])] = o
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return events, venues


def _meetup_venue(ev: dict, venues: dict):
    """Place of a Meetup event as 'Name, Street, Postcode Berlin' (Meetup's iCal has none)."""
    if ev.get("eventType") == "ONLINE":
        return "Online"
    v = ev.get("venue") or {}
    if isinstance(v, dict) and "__ref" in v:
        v = venues.get(v["__ref"].split(":")[-1], {})
    elif isinstance(v, dict) and v.get("id") and not v.get("name"):
        v = venues.get(str(v["id"]), v)
    if not isinstance(v, dict) or not v.get("name"):
        return None
    name = v.get("name", "").strip()
    if name.lower() in ("online event", "online"):
        return "Online"
    parts = [name]
    addr = (v.get("address") or "").strip()
    if addr and addr.lower() not in name.lower():
        parts.append(addr)
    pc = (v.get("postalCode") or "").strip()
    city = (v.get("city") or "").strip()
    tail = " ".join(x for x in (pc, city) if x)
    if tail and tail.lower() not in ", ".join(parts).lower():
        parts.append(tail)
    return re.sub(r",\s*(Germany|Deutschland)\s*$", "", ", ".join(parts))


def _meetup(html: str, url: str):
    """Meetup pages: a ticket fee is in feeSettings; no fee = free to attend,
    unless the organiser's own text names an entry fee (e.g. a €5 quiz).
    Also returns the place, which Meetup's calendar files leave out."""
    found, venues = _meetup_objects(html)
    want = re.search(r"/events/(\d+)", url or "")
    ev = next((o for o in found if want and str(o.get("id")) == want.group(1)), found[0] if found else None)
    if not ev:
        return None
    venue = _meetup_venue(ev, venues)
    fee = ev.get("feeSettings")
    if isinstance(fee, dict) and fee.get("amount"):
        try:
            v = float(fee["amount"])
            return {"is_free": v <= 0, "price": (f"€{v:g}" if v == int(v) else f"€{v:.2f}") if v > 0 else None,
                    "price_value": v if v > 0 else None, "venue": venue, "meetup_fee": v > 0}
        except Exception:
            return {"is_free": False, "price": None, "price_value": None, "venue": venue, "meetup_fee": True}
    desc = ev.get("description") or ""
    for lm in _PRICE_LABEL.finditer(desc):
        res = _snippet(lm.group(2))
        if res:
            return {**res, "venue": venue}
    disp, val = _entry_fee(desc)
    if val is not None:
        return {"is_free": False, "price": disp, "price_value": val, "venue": venue}
    if looks_donation(desc) and not looks_free(desc):
        return {"is_free": True, "price": "Donation", "price_value": None, "venue": venue}
    return {"is_free": True, "price": None, "price_value": None, "venue": venue}


def _classify_html(html: str, url: str = ""):
    """Return {is_free, price, price_value} or None if the page gives no signal."""
    if "meetup.com/" in (url or ""):
        res = _meetup(html, url)
        if res:
            return res
    if _STRUCT_FREE.search(html):
        return {"is_free": True, "price": None, "price_value": None}
    if _STRUCT_PAID.search(html):
        return {"is_free": False, "price": None, "price_value": None}
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    body = _CHROME.sub(" ", body)
    # 1) the event's own price field
    for m in _PRICE_EL.finditer(body):
        res = _snippet(_plain(m.group(2))[:120])
        if res:
            return res
    text = _plain(body)[:200000]
    for m in _PRICE_LABEL.finditer(text):
        res = _snippet(m.group(2))
        if res:
            return res
    # 2) the page's own words, about entry (not a plot that says "kostenlos")
    if looks_free(text):
        return {"is_free": True, "price": None, "price_value": None}
    if looks_donation(text):
        return {"is_free": True, "price": "Donation", "price_value": None}
    disp, val = detect_price(text)
    if val is not None:
        return {"is_free": False, "price": disp, "price_value": val}
    if _TICKET.search(text):
        return {"is_free": False, "price": None, "price_value": None}   # ticketed, price unknown
    # 3) nothing about this event itself: a venue-wide "Eintritt frei" in the
    #    page header (e.g. a municipal gallery) still counts — but only that
    #    exact kind of phrase, never a bare "Spenden" menu link.
    whole = _plain(re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
    if _FREE_STRONG.search(whole):
        return {"is_free": True, "price": None, "price_value": None}
    return None                                                          # unresolved


def resolve_prices(events: list, max_workers: int = 16) -> dict:
    """Fetch pages for is_free=None events and fill in what the page reveals.
    Mutates events in place; returns stats."""
    targets = [e for e in events if e.is_free is None and not getattr(e, "price_unlisted", False)
               and (e.url or "").startswith("http")]
    # Meetup's calendar files carry neither the place nor the fee: read every
    # Meetup event's page, whatever its description says about price.
    meetups = [e for e in events if "meetup.com/" in (e.url or "") and "/events/" in (e.url or "")
               and e not in targets]
    stats = {"checked": len(targets), "freed": 0, "priced": 0, "ticketed": 0, "unresolved": 0}
    if not targets and not meetups:
        return stats

    cache = _load()
    todo = list({e.url for e in targets + meetups
                 if e.url not in cache
                 or ("meetup.com/" in e.url and not (cache.get(e.url) or {}).get("venue"))})

    def work(url):
        try:
            return url, _classify_html(_fetch_html(url), url), True
        except Exception:
            return url, None, False          # fetch failed -> do NOT cache, retry next run

    if todo:
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            for url, res, fetched in ex.map(work, todo):
                if fetched:
                    cache[url] = res        # cache "no signal" too, so we don't refetch
    _save(cache)

    for e in meetups:
        res = cache.get(e.url) or {}
        if res.get("venue") and not e.venue:
            e.venue = res["venue"]
        # The Meetup page (ticket settings + the organiser's own fee wording) is
        # the authority; the calendar file's text guess ("orders over €10") is not.
        if "is_free" in res:
            e.is_free, e.price, e.price_value = res["is_free"], res.get("price"), res.get("price_value")
    # A page that several different events link to (a cinema's homepage, a
    # programme overview) talks about all of them at once: "free" on it says
    # nothing about one film. Such pages never make an event free.
    from urllib.parse import urlparse
    titles_at: dict = {}
    for e in events:
        titles_at.setdefault(e.url, set()).add((e.title or "").strip().lower())

    def listing_page(url):
        return not urlparse(url).path.strip("/") or len(titles_at.get(url, ())) > 1

    for e in targets:
        res = cache.get(e.url)
        if res and res.get("venue") and not e.venue:
            e.venue = res["venue"]
        if not res or (res.get("is_free") is True and listing_page(e.url)):
            stats["unresolved"] += 1
            continue
        e.is_free = res["is_free"]
        if res.get("price"):
            e.price = res["price"]
        if res.get("price_value") is not None:
            e.price_value = res["price_value"]
        if res["is_free"] is True:
            stats["freed"] += 1
        elif res.get("price_value") is not None:
            stats["priced"] += 1
        else:
            stats["ticketed"] += 1
    return stats

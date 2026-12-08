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
_CACHE_V = 2           # bump to re-check every page after a logic fix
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


def _meetup(html: str, url: str):
    """Meetup pages: a ticket fee is in feeSettings; no fee = free to attend,
    unless the organiser's own description names a price (e.g. a €5 quiz)."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except Exception:
        return None
    want = re.search(r"/events/(\d+)", url or "")
    found = []
    stack = [data]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if o.get("__typename") == "Event" and "feeSettings" in o:
                found.append(o)
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    ev = next((o for o in found if want and str(o.get("id")) == want.group(1)), found[0] if found else None)
    if not ev:
        return None
    fee = ev.get("feeSettings")
    if isinstance(fee, dict) and fee.get("amount"):
        try:
            v = float(fee["amount"])
            return {"is_free": v <= 0, "price": (f"€{v:g}" if v == int(v) else f"€{v:.2f}") if v > 0 else None,
                    "price_value": v if v > 0 else None}
        except Exception:
            return {"is_free": False, "price": None, "price_value": None}
    desc = ev.get("description") or ""
    for lm in _PRICE_LABEL.finditer(desc):
        res = _snippet(lm.group(2))
        if res:
            return res
    if looks_free(desc):
        return {"is_free": True, "price": None, "price_value": None}
    disp, val = detect_price(desc)
    if val is not None:
        return {"is_free": False, "price": disp, "price_value": val}
    return {"is_free": True, "price": None, "price_value": None}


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
    stats = {"checked": len(targets), "freed": 0, "priced": 0, "ticketed": 0, "unresolved": 0}
    if not targets:
        return stats

    cache = _load()
    todo = list({e.url for e in targets if e.url not in cache})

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

    for e in targets:
        res = cache.get(e.url)
        if not res:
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

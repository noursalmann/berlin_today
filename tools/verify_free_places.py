"""Check every candidate free place against its own website (step 2 of 2).

For each place with a website: is the site up, does it state an entry price
(museums and memorials must be free), and do the opening hours from
OpenStreetMap appear on the site. Writes tools/free_places_checked.json for
review; tools/finalise_free_places.py writes free_places.json from it.
"""
from __future__ import annotations
import json
import re
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sources.base import looks_free, detect_price  # noqa: E402

IN = ROOT / "tools" / "free_places_candidates.json"
OUT = ROOT / "tools" / "free_places_checked.json"
CTX = ssl.create_default_context()
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "de,en;q=0.8"}
INFO_LINK = re.compile(r'href=["\']([^"\']+)["\'][^>]*>\s*([^<]{0,60}(besuch|visit|eintritt|preise|tickets?|'
                       r'öffnungszeiten|opening|info|admission|plan|kontakt|contact|about|über|galerie|gallery|hours|'
                       r'standort|location|anfahrt)[^<]{0,40})<', re.I)
PRICE_CTX = re.compile(r"(eintritt|ticket|admission|preis|price|regulär|ermäßigt|erwachsene|adults?)"
                       r".{0,60}?(\d{1,2}(?:[.,]\d{2})?)\s?(€|eur|euro)|"
                       r"(\d{1,2}(?:[.,]\d{2})?)\s?(€|eur|euro).{0,40}?(eintritt|ticket|admission|ermäßigt|reduced)",
                       re.I | re.S)


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    r = urllib.request.urlopen(req, timeout=timeout, context=CTX)
    return r.geturl(), r.status, r.read(1_500_000).decode("utf-8", "ignore")


def plain(html):
    t = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    for a, b in (("&nbsp;", " "), ("&ndash;", "–"), ("&#8211;", "–"), ("&amp;", "&"), ("&euro;", "€")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t)


def hour_tokens(oh):
    """(start,end) hour pairs from OSM hours, e.g. [(10,18),(10,20)]."""
    return {(int(a), int(c)) for a, _, c, _ in re.findall(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", oh or "")}


def hours_on_page(pairs, text):
    if not pairs:
        return None
    found = 0
    for a, b in pairs:
        b12 = b - 12 if b > 12 else b
        rx = re.compile(rf"\b0?{a}(?:[:.]00)?\s*(?:uhr|h|am|a\.m\.)?\s*(?:–|-|—|bis|to|until)\s*"
                        rf"(?:{b}|{b12})(?:[:.]00)?\s*(?:uhr|h|pm|p\.m\.)?", re.I)
        if rx.search(text):
            found += 1
    return found / len(pairs)


def check(p):
    res = dict(p)
    url = p.get("url")
    if not url:
        res["site"] = "none"
        return res
    try:
        final, status, html = fetch(url)
    except Exception as exc:
        res["site"] = f"error {type(exc).__name__}: {str(exc)[:80]}"
        return res
    res["site"], res["final_url"] = "ok", final
    texts = [plain(html)]
    if p["kind"] in ("museum", "memorial", "gallery", "church", "library"):
        links = []
        for m in INFO_LINK.finditer(html):
            u = urljoin(final, m.group(1))
            if u.startswith("http") and u not in links and u.split("#")[0] != final.split("#")[0]:
                links.append(u)
        for u in links[:5]:
            try:
                texts.append(plain(fetch(u, 15)[2]))
            except Exception:
                pass
    text = " ".join(texts)
    res["hours_match"] = hours_on_page(hour_tokens(p["opening_hours"]), text)
    if p["kind"] in ("museum", "memorial"):
        free = re.search(r".{0,80}(eintritt\s*(ist\s*)?(frei|kostenlos)|freier eintritt|free (admission|entry)|"
                         r"admission( is)? free|entry( is)? free|kostenfrei|eintritt: frei).{0,80}", text, re.I)
        price = PRICE_CTX.search(text)
        res["free_text"] = free.group(0)[:200] if free else None
        res["price_text"] = text[max(0, price.start() - 40):price.end() + 40][:220] if price else None
    gone = re.search(r"(dauerhaft geschlossen|permanently closed|wir haben geschlossen|"
                     r"hat geschlossen|closed for good|schließt endgültig|ist geschlossen)", text, re.I)
    res["closed_text"] = text[max(0, gone.start() - 80):gone.end() + 80] if gone else None
    return res


def main():
    cands = json.loads(IN.read_text("utf-8"))
    with ThreadPoolExecutor(max_workers=16) as ex:
        out = list(ex.map(check, cands))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    from collections import Counter
    print(Counter((r["kind"], r.get("site", "")[:5]) for r in out))


if __name__ == "__main__":
    main()

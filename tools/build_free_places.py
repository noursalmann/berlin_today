"""Turn the OpenStreetMap snapshot into candidate free places (step 1 of 2).

Reads tools/osm_places_raw.json, keeps places that are free to walk into and
have real opening hours, a street address or exact location, and writes
tools/free_places_candidates.json. tools/verify_free_places.py then opens
every place's own website and writes the final free_places.json.
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sources.base import berlin_district  # noqa: E402

RAW = ROOT / "tools" / "osm_places_raw.json"
OUT = ROOT / "tools" / "free_places_candidates.json"

T = lambda e, k: (e.get("tags") or {}).get(k)

MEMORIAL_RX = re.compile(r"gedenkst|dokumentationszentrum|erinnerungsort|denkmal|mahnmal|"
                         r"topographie|stasi|mauer|widerstand|ehrenmal|wannsee", re.I)
SMALL_SQUARE = re.compile(r"platz$|^platz", re.I)
PUBLIC_LIB = re.compile(r"stadtteilbibliothek|mittelpunktbibliothek|bezirkszentralbibliothek|"
                        r"hauptbibliothek|^bibliothek (am|im|an|buch|frohnau|karow|lichtenrade|"
                        r"marienfelde|märkisches|reinickendorf|schöneberg|tempelhof|tiergarten)|"
                        r"-bibliothek\b|^[a-zäöüß]+bibliothek$|bücherei$", re.I)
NOT_PUBLIC_LIB = re.compile(r"patient|schul|gymnas|charité|universit|zweigbibliothek|campus|archiv|"
                            r"bundestag|hwr|escp|fachbibliothek|bildagentur|blinden|kinder|familien|"
                            r"zentralinstitut|forschung|kennedy|wiko|rechtswiss|mathemat|"
                            r"topographie|historischen museums|stiftung", re.I)
# Big libraries anyone can walk into without a card (public city libraries).
# University and state libraries are left out: their reading rooms need a card.
BIG_LIBRARIES = {"Philologische Bibliothek", "Amerika-Gedenkbibliothek (AGB)", "Berliner Stadtbibliothek (BStB)"}
GENERIC = re.compile(r"^(markt|wochenmarkt|food court|open air market|schloßplatz|wilhelmplatz|"
                     r"street food thursday|street food markt berlin)$", re.I)
# Landmarks and open-air memorials that are free and reachable at any time or
# at the stated hours (OSM "attraction"/"gallery"/"viewpoint" names).
# value: (kind, hours to use when OSM has none — only for open-air places
# with no gate, which can be visited at any time)
LANDMARKS = {"Brandenburger Tor": ("landmark", "24/7"),
             "Denkmal für die ermordeten Juden Europas": ("memorial", "24/7"),
             "East Side Gallery": ("memorial", "24/7"), "Checkpoint Charlie": ("landmark", "24/7"),
             "Glienicker Brücke": ("landmark", "24/7"), "Drachenberg": ("landmark", "24/7"),
             "Großer Ahrensfelder Berg": ("landmark", "24/7"),
             "Sowjetisches Ehrenmal Schönholzer Heide": ("memorial", None),
             "Philologische Bibliothek": ("library", None)}


def website(e):
    w = T(e, "website") or T(e, "contact:website") or T(e, "url")
    if w and not w.startswith("http"):
        w = "https://" + w
    return w


def address(e):
    st, no, pc = T(e, "addr:street"), T(e, "addr:housenumber"), T(e, "addr:postcode")
    if not st:
        return None
    return f"{st}{' ' + no if no else ''}{', ' + pc if pc else ''}"


def point(e):
    c = e.get("center") or e
    return (c.get("lat"), c.get("lon")) if c.get("lat") else (None, None)


def kind_of(e):
    q, name = e["_q"], T(e, "name") or ""
    if name in LANDMARKS:
        return LANDMARKS[name][0]
    if q == "museum":
        return "memorial" if MEMORIAL_RX.search(name) else "museum"
    if q == "gallery":
        return "gallery"
    if q == "park":
        return "park"
    if q == "worship":
        return "church"
    if q == "library":
        return "library"
    if q == "market":
        return "market"
    return None


def keep(e, k):
    name, oh, fee = T(e, "name") or "", T(e, "opening_hours"), (T(e, "fee") or "").lower()
    if not name or fee not in ("", "no", "donation"):
        return False
    if T(e, "disused") or T(e, "abandoned") or "(geschlossen)" in name.lower() or "closed" in name.lower():
        return False
    if name in LANDMARKS:
        return True
    if not oh or '"' in oh or "[" in oh or "+" in oh or "week" in oh or GENERIC.search(name) \
            or oh.strip().lower() in ("closed", "off") or not re.search(r"\d{1,2}:\d{2}|24/7", oh) \
            or "vereinbarung" in oh.lower() or "appointment" in oh.lower():
        return False                     # needs real, readable hours
    if k == "market" and oh.strip() == "24/7":
        return False
    if k in ("museum", "memorial", "gallery"):
        return bool(website(e)) and bool(address(e))
    if k == "park":
        return not SMALL_SQUARE.search(name)
    if k == "church":
        return T(e, "religion") in (None, "christian") and bool(address(e) or website(e))
    if k == "library":
        if name in BIG_LIBRARIES:
            return True
        return bool(PUBLIC_LIB.search(name)) and not NOT_PUBLIC_LIB.search(name)
    if k == "market":
        return True
    return False


def main():
    raw = json.loads(RAW.read_text("utf-8"))["elements"]
    out, seen = [], set()
    for e in raw:
        k = kind_of(e)
        if not k or not keep(e, k):
            continue
        name = T(e, "name").strip()
        key = (name.lower(), k)
        if key in seen:
            continue
        seen.add(key)
        lat, lon = point(e)
        addr = address(e)
        oh = T(e, "opening_hours") or (LANDMARKS.get(name) or (None, None))[1]
        if not oh:
            continue
        out.append({
            "name": name, "kind": k, "address": addr,
            "area": berlin_district(addr or "", "") if addr else None,
            "opening_hours": oh, "url": website(e),
            "lat": lat, "lon": lon, "osm": f"{e['type']}/{e['id']}",
            "fee_tag": T(e, "fee"), "museum_type": T(e, "museum"),
            "operator": T(e, "operator"), "description": T(e, "description"),
        })
    out.sort(key=lambda x: (x["kind"], x["name"].lower()))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    from collections import Counter
    print(len(out), Counter(x["kind"] for x in out))


if __name__ == "__main__":
    main()

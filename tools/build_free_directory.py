"""Build free_places.json: the Always free directory.

Only places you'd normally expect to pay for (Nour, 8 Dec 2026): museums,
exhibitions, memorials with exhibitions, non-profit art spaces and free
activities. Sources, each checked on the place's own website:
  tools/portal_free_museums.tsv  – museumsportal-berlin.de, filter "Eintritt frei"
  tools/free_places_extra.tsv    – district galleries, art spaces, activities
  tools/galleries.tsv            – INDEX Berlin + berliner-galerien.de (galleries, art spaces)
  tools/free_places_checked.json – non-profit art spaces from OpenStreetMap whose
                                   own sites show the same hours (see NONPROFIT)
"""
from __future__ import annotations
import json, re, sys, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sources.base import berlin_district  # noqa: E402
OUT = ROOT / "free_places.json"
NONPROFIT = {"Aedes Gallery", "European Roma Institute for Arts and Culture", "Galerie im Körnerpark", "GEDOK Berlin",
             "GISELA Freier Kunstraum Lichtenberg", "gr_und", "HilbertRaum", "Kommunale Galerie Berlin",
             "Kulturhaus Baumschulenweg", "KVOST", "Raum für drastische Maßnahmen", "Savvy Contemporary",
             "Scherben e.V.", "Spore-Haus", "station urbaner kulturen/nGbK Hellersdorf"}
NOTES = {"Aedes Gallery": "Architecture exhibitions.", "European Roma Institute for Arts and Culture": "Art and culture of Roma communities.",
         "Galerie im Körnerpark": "District-run gallery in the Körnerpark orangery.", "GEDOK Berlin": "Exhibitions by women artists.",
         "GISELA Freier Kunstraum Lichtenberg": "Non-profit art space in Lichtenberg.", "gr_und": "Artist-run project space.",
         "HilbertRaum": "Artist-run project space.", "Kommunale Galerie Berlin": "District-run gallery of Charlottenburg-Wilmersdorf.",
         "Kulturhaus Baumschulenweg": "District cultural centre with a gallery.", "KVOST": "Art association showing artists from Eastern Europe and Central Asia.",
         "Raum für drastische Maßnahmen": "Artist-run project space.", "Savvy Contemporary": "Art space for non-Western and decolonial perspectives.",
         "Scherben e.V.": "Non-profit art space.", "Spore-Haus": "Art and ecology space of the Spore Initiative.",
         "station urbaner kulturen/nGbK Hellersdorf": "nGbK's art space in Hellersdorf."}


def maps(lat, lon, street, zipc):
    if lat and lon:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    return "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(f"{street}, {zipc} Berlin")


def tsv(path):
    out = []
    for line in Path(path).read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        k, name, street, zipc, area, lat, lon, url, oh, note = [x.strip() for x in line.split("|")]
        addr = f"{street}, {zipc}" if zipc else street
        out.append({"name": name, "kind": k, "address": addr, "area": area or (berlin_district(addr, "") if zipc else None),
                    "opening_hours": oh, "url": url, "map": maps(lat, lon, street, zipc), "note": note})
    return out


def main():
    places = (tsv(ROOT / "tools" / "portal_free_museums.tsv") + tsv(ROOT / "tools" / "free_places_extra.tsv")
              + tsv(ROOT / "tools" / "galleries.tsv"))
    checked = json.loads((ROOT / "tools" / "free_places_checked.json").read_text("utf-8"))
    for p in checked:
        if p["name"] in NONPROFIT:
            places.append({"name": p["name"], "kind": "gallery", "address": p.get("address"), "area": p.get("area"),
                           "opening_hours": re.sub(r";(?=\S)", "; ", p["opening_hours"]).replace("Sa-Su", "Sa,Su"),
                           "url": p.get("final_url") or p["url"],
                           "map": maps(p.get("lat"), p.get("lon"), p.get("address") or "", ""), "note": NOTES.get(p["name"], "")})
    seen, final = set(), []
    for p in places:
        key = re.sub(r"[^a-z0-9]", "", (p["name"] + (p.get("address") or "")[:6]).lower())
        if key in seen:
            continue
        seen.add(key)
        final.append(p)
    final.sort(key=lambda x: (x["kind"], x["name"].lower()))
    OUT.write_text(json.dumps(final, ensure_ascii=False, indent=1) + "\n", "utf-8")
    from collections import Counter
    print(len(final), Counter(x["kind"] for x in final))


if __name__ == "__main__":
    main()

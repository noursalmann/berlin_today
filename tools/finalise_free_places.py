"""Write free_places.json from the checked candidates (step 3 of 3).

Rules (so every place on the site is free and its hours are right):
  • museums & memorials: only the ones below, each confirmed free on its own
    site (or a public open-air memorial); hours as the site states them.
  • galleries, libraries, churches, markets: the site must be up and show the
    same opening hours as OpenStreetMap.
  • parks and open-air landmarks: public and open at the hours OSM gives.
"""
from __future__ import annotations
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IN = ROOT / "tools" / "free_places_checked.json"
OUT = ROOT / "free_places.json"

# name in OSM -> (display name or None, hours override or None, note)
MUSEUMS = {
    "Denkmal für die ermordeten Juden Europas": ("Memorial to the Murdered Jews of Europe", None,
        "Field of 2,711 concrete slabs near the Brandenburg Gate; open day and night."),
    "East Side Gallery": (None, None, "1.3 km of the Berlin Wall painted by artists in 1990, along the Spree."),
    "Dokumentationszentrum Flucht, Vertreibung, Versöhnung": (None, None,
        "Exhibition on flight and forced migration in 20th-century Europe, at Anhalter Bahnhof."),
    "Dokumentationszentrum NS-Zwangsarbeit": (None, "Tu-Su 10:00-18:00; Dec 24 off; Dec 31 off",
        "Former forced-labour camp in Schöneweide, with exhibitions on Nazi forced labour."),
    "Gedenkstätte Köpenicker Blutwoche": (None, "Tu,Th 10:00-18:00; Sa,Su 14:00-18:00",
        "Memorial in the former prison where the SA murdered opponents in June 1933."),
    "Gedenkstätte Plötzensee": (None, "09:00-17:00; Dec 24-26 off; Dec 31 off; Jan 01 off",
        "Memorial in the former execution shed of Plötzensee prison."),
    "Informationsort Schwerbelastungskörper": (None, None,
        "Huge concrete test block built for Hitler's planned 'Germania'; open April to October."),
    "Abguss-Sammlung Antiker Plastik": (None, None, "Plaster casts of ancient Greek and Roman sculpture."),
    "Anti-Kriegs-Museum": (None, None, "Small peace museum in Wedding, founded in 1925."),
    "Erlebnis Europa": (None, None, "Interactive exhibition about the European Union, on Unter den Linden."),
    "Kurt Mühlenhaupt Museum": (None, "We-Su 14:00-18:00", "Paintings by the Kreuzberg artist Kurt Mühlenhaupt."),
    "Mies van der Rohe Haus": (None, "Tu-Su 11:00-17:00; Dec 01-Jan 10 Tu-Su 09:30-15:30; Dec 21-Jan 04 off",
        "Villa by Mies van der Rohe (1933) by Lake Obersee, now showing contemporary art."),
    "Militär-Historisches Museum Berlin-Gatow": (None, None, "Air force museum with aircraft on the former Gatow airfield."),
    "Mitte Museum": (None, None, "District museum on the history of Mitte, Wedding and Tiergarten."),
    "Museum Blindenwerkstatt Otto Weidt": (None, None,
        "Workshop where Otto Weidt hid and protected blind and deaf Jewish workers."),
    "Museum Charlottenburg-Wilmersdorf in der Villa Oppenheim": (None, None,
        "District museum and art collection in a villa by Schloss Charlottenburg."),
    "Museum der Trostfrauen": (None, None, "Museum on the 'comfort women' forced into sexual slavery by Japan's army."),
    "Museum des Kapitalismus": (None, None, "Hands-on exhibition explaining how capitalism works."),
    "Museum in der Kulturbrauerei": (None, None, "Permanent exhibition on everyday life in East Germany."),
    "Museum Köpenick": (None, None, "District museum on Köpenick's history, in the old town."),
    "Museum Treptow": (None, None, "District museum on Treptow's history."),
    "Museum Pankow": (None, None, "District museum on Pankow's history."),
    "SA-Gefängnis Papestraße": (None, None, "Memorial in a former SA prison of 1933."),
    "Schöneberg Museum": (None, None, "District museum on Schöneberg's history."),
    "Tempelhof Museum": (None, None, "District museum on Tempelhof's history."),
    "Tränenpalast": (None, None, "The former border-crossing hall at Friedrichstraße station, about divided Germany."),
    "Industriesalon Schöneweide": (None, "Oct-Mar Th-Su 13:00-17:00; Apr-Sep Th-Su 14:00-18:00",
        "Museum of Schöneweide's electrical industry. From 9 January 2027 to the end of January: Saturdays and Sundays only."),
}
LANDMARK_NOTES = {
    "Brandenburger Tor": ("Brandenburg Gate", "Berlin's best-known landmark, at Pariser Platz."),
    "Checkpoint Charlie": (None, "Former Allied border crossing on Friedrichstraße, with an open-air exhibition."),
    "Glienicker Brücke": ("Glienicke Bridge", "The Cold War 'bridge of spies' to Potsdam."),
    "Drachenberg": (None, "Hill made of war rubble next to Teufelsberg, with wide views over Berlin."),
    "Großer Ahrensfelder Berg": (None, "Hill on the edge of Marzahn with views over the city."),
    "Philologische Bibliothek": ("Philological Library (“The Berlin Brain”)", "Norman Foster's brain-shaped library at the Free University."),
}
# shops, bars, a kids' space, and art spaces that charge entry
SKIP_GALLERY = re.compile(r"shop|goldschmiede|kids|museum of future|zemin|q gallery|colory|palaispopulaire|alfred ehrhardt", re.I)
SKIP_LIBRARY = {"Kunstbibliothek"}            # reading room needs a card
HOURS_OK = 0.5
# Always free = places you'd normally expect to pay for (her rule, 8 Dec 2026):
# museums, exhibitions, memorials with exhibitions, non-profit art spaces and
# free activities. No parks, markets, libraries, churches, open-air landmarks
# or commercial (selling) galleries.
KEEP_KINDS = {"museum", "memorial", "gallery"}
OPEN_AIR = {"East Side Gallery", "Denkmal für die ermordeten Juden Europas"}
NONPROFIT = {"Aedes Gallery", "European Roma Institute for Arts and Culture", "Galerie im Körnerpark", "GEDOK Berlin",
             "GISELA Freier Kunstraum Lichtenberg", "gr_und", "HilbertRaum", "Kommunale Galerie Berlin",
             "Kulturhaus Baumschulenweg", "KVOST", "neue Gesellschaft für bildende Kunst (nGbK)",
             "Neuer Berliner Kunstverein", "Raum für drastische Maßnahmen", "Savvy Contemporary", "Scherben e.V.",
             "Spore-Haus", "station urbaner kulturen/nGbK Hellersdorf"}


def maps(p):
    if p.get("lat"):
        return f"https://www.google.com/maps/search/?api=1&query={p['lat']},{p['lon']}"
    return None


def note_for(p):
    n = p["name"].lower()
    if p["kind"] == "library":
        return "Public library: free to walk in and read."
    if p["kind"] == "market":
        if "markthalle" in n:
            return "Indoor market hall."
        if "öko" in n:
            return "Organic market."
        if any(w in n for w in ("floh", "trödel", "antik", "flow")):
            return "Flea market."
        if "kunst" in n or "stoff" in n:
            return "Art and design market."
        return "Food market."
    if p["kind"] == "church":
        return "Church, open to visitors at these times."
    return ""


def main():
    rows = json.loads(IN.read_text("utf-8"))
    out = []
    for p in rows:
        k, name = p["kind"], p["name"]
        if k not in KEEP_KINDS or name in OPEN_AIR or (k == "gallery" and name not in NONPROFIT):
            continue
        ok_site = p.get("site") == "ok"
        hm = p.get("hours_match")
        disp, hours, note = None, p["opening_hours"], None
        if k in ("museum", "memorial"):
            if name not in MUSEUMS:
                continue
            disp, h2, note = MUSEUMS[name]
            hours = h2 or hours
        elif k == "landmark" or name in LANDMARK_NOTES:
            disp, note = LANDMARK_NOTES.get(name, (None, ""))
            if k == "library" and not ok_site:
                continue
        elif k == "gallery":
            if not ok_site or (hm or 0) < HOURS_OK or SKIP_GALLERY.search(name):
                continue
        elif k in ("library", "church"):
            if name == "Kaiser-Wilhelm-Gedächtniskirche":
                continue                      # the new church below has the visiting hours
            if not ok_site or (hm or 0) < HOURS_OK or name in SKIP_LIBRARY:
                continue
        elif k == "market":
            if not ok_site or (hm or 0) < HOURS_OK:
                continue
        elif k == "park":
            pass
        else:
            continue
        out.append({
            "name": disp or name, "kind": k, "address": p.get("address"), "area": p.get("area"),
            "opening_hours": hours, "url": p.get("final_url") or p.get("url") or maps(p),
            "map": maps(p), "note": note if note is not None else note_for(p),
        })
    out.sort(key=lambda x: (x["kind"], x["name"].lower()))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", "utf-8")
    from collections import Counter
    print(len(out), Counter(x["kind"] for x in out))


if __name__ == "__main__":
    main()

"""Galleries and art spaces from INDEX Berlin (indexberlin.com/venues) and the
Berlin galleries association's list (berliner-galerien.de/orte), read 9 Dec 2026.
Both list each venue's own opening hours. Writes tools/galleries.tsv in the
same format as portal_free_museums.tsv. Paid institutions are left out.
"""
import json, re, sys
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from index_hours import osm as index_osm

# commercial galleries (free to walk in) -> kind "commercial"
INDEX_COMMERCIAL = """BASTIAN|Galerie Guido W. Baudach|Galerie Isabella Bortolozzi|BQ|Galerie Buchholz|Buchmann Galerie|Capitain Petzel|carlier | gebauer|ChertLüdde|Contemporary Fine Arts|Crone Berlin|Galerie Volker Diehl|DITTRICH & SCHLECHTRIEM|Ebensperger|Edition Block|Galerie EIGEN + ART Berlin|EIGEN + ART Lab|Galerie Kai Erdmann|Konrad Fischer Galerie|Galerie Thomas Fischer|Lars Friedrich|Galerie Friese|Future Gallery|Galerie Edu|max goelitz|Robert Grunenberg|Galerie Michael Haas|HAUNT|Haverkampf Leistenschneider|Galerie Max Hetzler I|Galerie Max Hetzler II|Hua International|Anton Janizewski|Galerie Judin|kajetan|Klemm's|Galerie Russi Klenner|KOW|Kraupa-Tuskany Zeidler|KWADRAT|Tanya Leighton|alexander levy|LOOCK Galerie|LOUCHE OPS|Laura Mars Gallery|Galerie Max Mayer|Meyer Riegger|Galerie Molitor|MOUNTAINS|Galerie Nagel Draxler|Nagel Draxler Kabinett|Galerie Neu|neugerriemschneider|Dorothée Nilsson Gallery|Nizza|Galerie Nordenhake|Galerie Georg Nothelfer|OFFICE IMPART|Persons Projects|Galeria Plan B|præsent|PSM|Schiefe Zähne|Esther Schipper|Galerie Thomas Schulte|Société|soft power|Soy Capitán|Sprüth Magers|Walter Storms Galerie|Studio Hanniball|Super Super Markt|Galerie Barbara Thumm|Trautwein Herleth|Galerie Tanja Wagner|Wentrup|Galerie Michael Werner|Barbara Wien|Shahin Zarinbal|Zilberman|Zwinger Galerie""".split("|")
# fix the split of "carlier | gebauer"
INDEX_COMMERCIAL = [x.strip() for x in "|".join(INDEX_COMMERCIAL).replace("carlier | gebauer", "carlier ¦ gebauer").split("|")]
INDEX_COMMERCIAL = [x.replace("¦", "|") for x in INDEX_COMMERCIAL]
# non-profit / district-run spaces -> kind "gallery" (shown as "Art spaces")
INDEX_SPACES = {"Galerie im Turm": "District-run gallery at Frankfurter Tor.",
                "Studio | Galerie Nord": "District-run project space of Kunstverein Tiergarten.",
                "Haus am Kleistpark": "District-run exhibition house in Schöneberg.",
                "Schwartzsche Villa": "District-run gallery in a 19th-century villa in Steglitz.",
                "Schloss Biesdorf": "District-run gallery in a small palace in its park.",
                "Gutshaus Steglitz": "District-run gallery in the Wrangel manor house.",
                "CCA Berlin – Center for Contemporary Arts": "Non-profit art centre at Breitscheidplatz.",
                "ifa-Galerie Berlin": "Gallery of the Institute for Foreign Cultural Relations.",
                "Deutscher Künstlerbund": "Exhibitions by the national artists' association.",
                "Kunstverein am Rosa–Luxemburg–Platz": "Small non-profit art association.",
                "Kunstquartier Bethanien – Studio 1": "District-run exhibition room in the Bethanien.",
                "Michel Majerus Estate": "The late painter Michel Majerus's studio and archive."}
FIXED_HOURS = {"Nagel Draxler Kabinett": "Tu-Fr 11:00-18:00; Sa 12:00-18:00"}   # Sunday was Art Week only
LVBG_COMMERCIAL = """68projects by KORNFELD|Galerie Albrecht|ANAHITA SADIGHI|BBA Gallery|Galerie Bernet Bertram|Galerie Brusberg Wunderkammer|galerie burster|CAMERA WORK|Galerie Creative Game|Galerie Deschler Berlin|Galerie Horst Dietrich|Galerie Dittmar|GALERIE FRIEDMANN-HAHN|Galerie Gegen & Lücke|Hilleckes Gallery|JARMUSCHEK + PARTNER|JRGallery|Köppe Contemporary|KORNFELD Galerie Berlin|Galerie Kremers|Galerie Kuchling|Contemporary Art|Galerie Martin Mertens|mianki.Gallery|Migrant Bird Space|Galerie Mond Fine Arts - Frieda Vogel|ROBERT MORAT GALERIE|Galerie Mutare|Noack Galerie|nüüd.berlin|Galerie Poll|Galerie Anna Probst|Galerie Sandau|Galerie Schlagsahne|SCHMALFUSS BERLIN - contemporary fine arts|Semjon Contemporary|Galerie Sievi|galerie son|Galerie Springer Berlin|subjectobject|GALERIE TAMMEN|Taubert Contemporary|Under The Mango Tree|Kunsthandel Wolfgang Werner|Art Cru""".split("|")
RENAME = {"Contemporary Art": "Galerie Gilla Lörcher", "Freundeskreis Willy-Brandt-Haus e.V.": "Willy-Brandt-Haus exhibitions"}
LVBG_SPACES = {"Galerie Kulturhaus": ("Galerie Kulturhaus Spandau", "District-run gallery in Spandau's cultural centre."),
               "Galerie Pankow": ("Galerie Pankow", "District-run gallery in Pankow."),
               "Galerie Parterre": ("Galerie Parterre", "District-run gallery in the Kulturbrauerei area, open evenings."),
               "Polnisches Institut Berlin": ("Polish Institute", "Exhibitions of the Polish cultural institute."),
               "Verein Berliner Künstler (VBK)": ("Verein Berliner Künstler", "Exhibitions of Berlin's oldest artists' association (1841)."),
               "Freundeskreis Willy-Brandt-Haus e.V.": ("Willy-Brandt-Haus exhibitions", "Art and photo exhibitions in the SPD headquarters. Bring ID."),
               "Lothar Wolleh Raum": ("Lothar Wolleh Raum", "Space for the photographer Lothar Wolleh's work."),
               "Kommunale Galerie Berlin": ("Kommunale Galerie Berlin", "District-run gallery of Charlottenburg-Wilmersdorf.")}
LVBG_FIXED = {"Kommunale Galerie Berlin": "Tu,Th,Fr 10:00-18:00; We 10:00-19:00; Sa,Su 11:00-19:00; Dec 21-Jan 01 off; Dec 29-30 10:00-18:00"}
DE = {"Mo": "Mo", "Di": "Tu", "Mi": "We", "Do": "Th", "Fr": "Fr", "Sa": "Sa", "So": "Su"}


def lvbg_osm(h):
    rules = []
    for m in re.finditer(r"\b(Mo|Di|Mi|Do|Fr|Sa|So)(?:–(Mo|Di|Mi|Do|Fr|Sa|So))?\s+(\d{1,2})(?::(\d{2}))?–(\d{1,2})(?::(\d{2}))?h", h):
        d = DE[m.group(1)] + ("-" + DE[m.group(2)] if m.group(2) else "")
        rules.append(f"{d} {int(m.group(3)):02d}:{m.group(4) or '00'}-{int(m.group(5)):02d}:{m.group(6) or '00'}")
    return "; ".join(rules)


def zip_area(desc):
    m = re.search(r"//\s*(.*?)\s*//", desc or "")
    s = m.group(1) if m else ""
    z = re.search(r"\b(1[0-4]\d{3})\b", s)
    street = re.split(r"\s+(Mitte|Kreuzberg|Charlottenburg|Tiergarten|Schöneberg|Wilmersdorf|Moabit|Wedding|Neukölln|Friedrichshain|Prenzlauer Berg|Dahlem|Treptow|Lichtenberg|Weißensee|Zehlendorf|Steglitz|Westend)\b", s)[0]
    street = re.sub(r"\s+1[0-4]\d{3}.*$", "", street).strip()
    return street, (z.group(1) if z else "")


def main():
    rows = []
    idx = json.loads((HERE / "src_index_berlin.json").read_text("utf-8"))
    seen_names = set()
    for v in idx:
        n = v["name"]
        kind = "commercial" if n in INDEX_COMMERCIAL else ("gallery" if n in INDEX_SPACES else None)
        if not kind:
            continue
        oh = FIXED_HOURS.get(n) or index_osm(v.get("hours"))
        if not oh:
            continue
        street, z = zip_area(v.get("desc"))
        key = (n.lower(), street)
        if key in seen_names:
            continue
        seen_names.add(key)
        dup = sum(1 for x in idx if x["name"] == n) > 1
        name = f"{n} ({street.split(',')[0]})" if dup else n
        rows.append([kind, name.replace("|", "/"), street, z, "", v.get("lat", ""), v.get("lon", ""), v.get("web") or v["url"], oh,
                     INDEX_SPACES.get(n, "")])
    lv = json.loads((HERE / "src_berliner_galerien.json").read_text("utf-8"))
    have = {re.sub(r"[^a-z]", "", r[1].lower())[:14] for r in rows}
    for e in lv:
        n = e["name"]
        if n in LVBG_COMMERCIAL:
            kind, disp, note = "commercial", RENAME.get(n, n), ""
        elif n in LVBG_SPACES:
            kind, (disp, note) = "gallery", LVBG_SPACES[n]
        else:
            continue
        k = re.sub(r"[^a-z]", "", disp.lower())[:14]
        if k in have:
            continue
        have.add(k)
        oh = LVBG_FIXED.get(n) or lvbg_osm(e["hours"])
        if not oh:
            continue
        street = e["addr"].split(" / ")[0].strip()
        url = e["url"] or ""
        if url and not url.startswith("http"):
            url = "https://" + url
        rows.append([kind, disp, street, "", "", "", "", url, oh, note])
    out = ["# Galleries and art spaces from INDEX Berlin and berliner-galerien.de (venue hours), read 9 Dec 2026.",
           "# kind | name | street | zip | district | lat | lon | website | OSM hours | note"]
    out += [" | ".join(str(x) for x in r) for r in rows]
    (HERE / "galleries.tsv").write_text("\n".join(out) + "\n", "utf-8")
    from collections import Counter
    print(len(rows), Counter(r[0] for r in rows))


if __name__ == "__main__":
    main()

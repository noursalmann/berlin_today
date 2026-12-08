"""Pull Berlin's free-to-enter places from OpenStreetMap (Overpass API).

Writes tools/osm_places_raw.json: every museum, gallery, notable memorial,
landmark, park, garden, church, library, market hall and viewpoint inside the
Berlin state boundary, with OSM's address, opening hours, website and fee tags.
tools/build_free_places.py turns that into the curated free_places.json.
Run by .github/workflows/osm.yml (the cloud session can't reach Overpass).
"""
import json, time, urllib.request, urllib.parse
from pathlib import Path

OUT = Path(__file__).with_name("osm_places_raw.json")
Q = """[out:json][timeout:240];
area["ISO3166-2"="DE-BE"]->.b;
(
  nwr["tourism"="museum"](area.b);
  nwr["tourism"="gallery"](area.b);
  nwr["tourism"="attraction"]["name"](area.b);
  nwr["historic"="memorial"]["name"]["wikidata"](area.b);
  nwr["historic"="monument"]["name"](area.b);
  nwr["leisure"~"^(park|garden)$"]["name"]["wikidata"](area.b);
  nwr["amenity"="place_of_worship"]["name"]["wikidata"](area.b);
  nwr["amenity"="library"]["name"](area.b);
  nwr["amenity"="marketplace"]["name"](area.b);
  nwr["tourism"="viewpoint"]["name"](area.b);
  nwr["amenity"="arts_centre"]["name"](area.b);
);
out tags center;"""
SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.private.coffee/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]


def main():
    last = None
    for s in SERVERS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(s, data=urllib.parse.urlencode({"data": Q}).encode(),
                                             headers={"User-Agent": "berlin_today/1.0 (github.com/noursalmann/berlin_today)"})
                raw = urllib.request.urlopen(req, timeout=300).read()
                d = json.loads(raw)
                els = d.get("elements") or []
                if len(els) < 100:
                    raise RuntimeError(f"only {len(els)} elements")
                OUT.write_text(json.dumps({"server": s, "fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                           "elements": els}, ensure_ascii=False), "utf-8")
                print(f"{len(els)} elements from {s}")
                return
            except Exception as exc:
                last = exc
                print(f"{s} attempt {attempt+1}: {exc}")
                time.sleep(20)
    raise SystemExit(f"all servers failed: {last}")


if __name__ == "__main__":
    main()

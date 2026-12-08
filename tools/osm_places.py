"""Pull Berlin's free-to-enter places from OpenStreetMap (Overpass API).

Writes tools/osm_places_raw.json: museums, galleries, notable memorials,
landmarks, parks, gardens, churches, libraries, market halls and viewpoints
inside Berlin, with OSM's address, opening hours, website and fee tags.
Errors go to tools/osm_log.txt so they can be read from the repo.
Run by .github/workflows/osm.yml (the cloud session can't reach Overpass).
"""
import json, time, urllib.request, urllib.parse
from pathlib import Path

HERE = Path(__file__).parent
OUT, LOG = HERE / "osm_places_raw.json", HERE / "osm_log.txt"
AREA = 'area["ISO3166-2"="DE-BE"]["admin_level"="4"]->.b;'
PARTS = {
    "museum":   'nwr["tourism"="museum"](area.b);',
    "gallery":  'nwr["tourism"="gallery"](area.b);nwr["amenity"="arts_centre"]["name"](area.b);',
    "attraction": 'nwr["tourism"="attraction"]["name"](area.b);',
    "memorial": 'nwr["historic"~"^(memorial|monument)$"]["name"]["wikidata"](area.b);',
    "park":     'nwr["leisure"~"^(park|garden)$"]["name"]["wikidata"](area.b);',
    "worship":  'nwr["amenity"="place_of_worship"]["name"]["wikidata"](area.b);',
    "library":  'nwr["amenity"="library"]["name"](area.b);',
    "market":   'nwr["amenity"="marketplace"]["name"](area.b);',
    "viewpoint": 'nwr["tourism"="viewpoint"]["name"](area.b);',
}
SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.private.coffee/api/interpreter",
           "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
log = []


def ask(q):
    last = None
    for s in SERVERS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    s, data=urllib.parse.urlencode({"data": q}).encode(),
                    headers={"User-Agent": "berlin_today/1.0 (github.com/noursalmann/berlin_today)",
                             "Accept": "application/json"})
                raw = urllib.request.urlopen(req, timeout=200).read()
                return json.loads(raw).get("elements") or [], s
            except Exception as exc:
                body = ""
                if hasattr(exc, "read"):
                    try:
                        body = exc.read()[:300].decode("utf-8", "ignore")
                    except Exception:
                        pass
                last = f"{s} try {attempt+1}: {type(exc).__name__}: {exc} {body}"
                log.append(last)
                time.sleep(15 * (attempt + 1))
    raise RuntimeError(last)


def main():
    out, seen = [], set()
    for name, part in PARTS.items():
        q = f"[out:json][timeout:180];{AREA}({part});out tags center;"
        try:
            els, srv = ask(q)
            log.append(f"{name}: {len(els)} from {srv}")
        except Exception as exc:
            log.append(f"{name}: FAILED {exc}")
            continue
        for e in els:
            k = (e["type"], e["id"])
            if k not in seen:
                seen.add(k)
                e["_q"] = name
                out.append(e)
        time.sleep(5)
    if out:
        OUT.write_text(json.dumps({"fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                   "elements": out}, ensure_ascii=False), "utf-8")
    log.append(f"total {len(out)}")
    LOG.write_text("\n".join(log) + "\n", "utf-8")
    print("\n".join(log))


if __name__ == "__main__":
    main()

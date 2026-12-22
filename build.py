#!/usr/bin/env python3
"""Build one GeoJSON file per US county, holding every version of its
boundary, from the Newberry Library's Atlas of Historical County Boundaries.

    python3 build.py                 # downloads the Atlas file once, to source/
    python3 build.py --source X.kmz  # or uses one already here

Writes counties/<id>.geojson and index.json. Needs only Python itself.

The source is the Atlas's national file, simplified by the Newberry to 0.001
degrees. It gives a county one ID for its whole life, through changes of name
(Cass, then Bartow) and of state (Dakota Territory, then South Dakota), and
neighbouring counties share exactly the same border points.
"""
import argparse
import collections
import html
import io
import json
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE_URL = "https://publications.newberry.org/ahcb/downloads/kmz/US_HistCounties_Gen001_KMZ.zip"
# The day the Atlas's survey stops. A county that "ends" then still exists,
# so its last version is given no end date.
SURVEY_END = "2000-12-31"
DECIMALS = 5  # about 1 m


def text(raw: bytes) -> str:
    # The file says it is UTF-8, but some of its text is Windows-1252.
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        value = raw.decode("cp1252", "replace")
    value = value.strip()
    if value.startswith("<![CDATA[") and value.endswith("]]>"):
        return value[9:-3].strip()
    return html.unescape(value)


def placemarks(kmz: Path):
    """Each boundary's raw XML, without reading the whole file into memory."""
    with zipfile.ZipFile(kmz) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith(".kml"))
        with archive.open(name) as kml:
            buffer = b""
            while chunk := kml.read(1 << 22):
                buffer += chunk
                while (end := buffer.find(b"</Placemark>")) >= 0:
                    mark = buffer[buffer.find(b"<Placemark"):end]
                    buffer = buffer[end + len(b"</Placemark>"):]
                    if b"<Polygon" in mark:
                        yield mark


def signed_area(ring):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))


def read_ring(raw: bytes, outer: bool):
    ring = []
    for item in raw.split():
        lon, lat = item.split(b",")[:2]
        point = [round(float(lon), DECIMALS), round(float(lat), DECIMALS)]
        if not ring or ring[-1] != point:
            ring.append(point)
    if len(ring) < 4 or ring[0] != ring[-1]:
        return None
    # GeoJSON: outer rings run counterclockwise, holes clockwise.
    return ring if (signed_area(ring) > 0) == outer else ring[::-1]


def read_version(mark: bytes) -> dict:
    fields = {k.decode(): text(v) for k, v in
              re.findall(rb'<SimpleData name="(\w+)">(.*?)</SimpleData>', mark, re.S)}
    span = re.search(rb"<begin>(.*?)</begin>\s*<end>(.*?)</end>", mark, re.S)
    polygons = []
    for polygon in re.findall(rb"<Polygon>(.*?)</Polygon>", mark, re.S):
        rings = []
        for kind, body in re.findall(rb"<(outer|inner)BoundaryIs>(.*?)</\1BoundaryIs>", polygon, re.S):
            for raw in re.findall(rb"<coordinates>(.*?)</coordinates>", body, re.S):
                rings.append((kind == b"outer", read_ring(raw, kind == b"outer")))
        if rings and rings[0][0] and rings[0][1]:
            polygons.append([rings[0][1]] + [r for outer, r in rings[1:] if r and not outer])
    return {"id": fields["ID"], "name": fields["NAME"], "fips": fields["FIPS"],
            "state": fields["STATE_TERR"], "change": fields["CHANGE"],
            "citation": fields["CITATION"], "begin": text(span[1]), "end": text(span[2]),
            "polygons": polygons}


def is_county(version_id: str, name: str) -> bool:
    """False for land in no county, and for whole states and territories
    (whose IDs have no underscore)."""
    return "_" in version_id and not re.search(r"\b(NCA|NDA|NPA)\b", name)


SMALL_WORDS = {"and", "of", "the", "qui"}
SPELLINGS = {"dekalb": "DeKalb", "desoto": "DeSoto", "dupage": "DuPage", "lasalle": "LaSalle",
             "lagrange": "LaGrange", "laporte": "LaPorte", "lamoure": "LaMoure"}
ABBREVIATIONS = {"New Pur.": "New Purchase", "Jud.": "Judicial", "Hts.": "Heights", "Res.": "Reserve",
                 "Mil Res": "Military Reserve", "Ft.": "Fort", "Terr.": "Territory", "I.s.": "I.S.",
                 "Dc Part": "DC part"}
QUALIFIERS = {"ext": "extinct", "orig": "original", "2nd": "second", "IC": "city",
              "Jud. Co.": "judicial county", "JC": "judicial county", "w": "water", "pt": "part"}


def place_name(atlas_name: str) -> str:
    """"ST. MARY'S (ext)" -> "St. Mary's (extinct)"."""
    match = re.fullmatch(r"(.*?)\s*(?:\((.*)\))?", atlas_name)
    base, qualifier = match[1], match[2]

    def word(match_):
        raw = match_[0]
        lower = raw.lower()
        if lower in SMALL_WORDS and match_.start() > 0:
            return lower
        if lower in SPELLINGS:
            return SPELLINGS[lower]
        if lower.startswith("mc") and len(lower) > 3:
            return "Mc" + lower[2:].capitalize()
        if re.match(r"[ol]'\w", lower):
            return lower[0].upper() + "'" + lower[2:].capitalize()
        return lower.capitalize()

    # Names already in mixed case ("Abbeville Dist.") are left as they are.
    if re.sub(r"\bMc|New Pur\.", "MC", base).isupper():
        base = re.sub(r"[^\s\-]+", word, base)
    base = re.sub(r"\bDist\b\.?", "District", base)
    base = re.sub(r"\bPrec\b\.?", "Precinct", base)
    base = re.sub(r"\bP\.$", "Parish", base)
    for short, full in ABBREVIATIONS.items():
        base = re.sub(rf"\b{re.escape(short)}(?!\w)", full, base)
    # A state or territory in the brackets repeats what `state` says.
    kept = [QUALIFIERS[q.strip()] for q in (qualifier or "").replace("orig.", "orig").split(",")
            if q.strip() in QUALIFIERS]
    return f"{base} ({', '.join(kept)})" if kept else base


def county(versions: list) -> tuple:
    """One county's GeoJSON and its line in the index."""
    versions = sorted(versions, key=lambda v: v["begin"])
    last = versions[-1]
    name = place_name(last["name"])
    # Every version has the same `name`: that is how Gramps Connect knows
    # they are versions of one boundary, and shows one at a time. What the
    # county was called then is in `nameThen`.
    title = f"{name}, {last['state']}"
    features = []
    for v in versions:
        span = {"begin": v["begin"]}
        if v["end"] != SURVEY_END:
            span["end"] = v["end"]
        features.append({
            "type": "Feature",
            "properties": {"name": title, "timespan": span, "nameThen": place_name(v["name"]),
                           "stateThen": v["state"], "change": v["change"], "citation": v["citation"]},
            "geometry": {"type": "MultiPolygon", "coordinates": v["polygons"]},
        })
    points = [p for v in versions for polygon in v["polygons"] for p in polygon[0]]
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    entry = {"id": last["id"], "name": name, "state": last["state"],
             "begin": versions[0]["begin"], "versions": len(versions),
             "bbox": [min(lons), min(lats), max(lons), max(lats)]}
    if last["fips"]:
        entry["fips"] = last["fips"]
    if last["end"] != SURVEY_END:
        entry["end"] = last["end"]
    former = list(dict.fromkeys(place_name(v["name"]) for v in versions))
    if other := [n for n in former if n != name]:
        entry["otherNames"] = other
    states = list(dict.fromkeys(v["state"] for v in versions))
    if other := [s for s in states if s != last["state"]]:
        entry["otherStates"] = other
    return {"type": "FeatureCollection", "features": features}, entry


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def download(folder: Path) -> Path:
    folder.mkdir(exist_ok=True)
    kmz = folder / "US_HistCounties_Gen001.kmz"
    if not kmz.exists():
        print("Downloading", SOURCE_URL, flush=True)
        with urllib.request.urlopen(SOURCE_URL) as reply:
            with zipfile.ZipFile(io.BytesIO(reply.read())) as archive:
                inner = next(n for n in archive.namelist() if n.lower().endswith(".kmz"))
                partial = kmz.with_suffix(".part")
                partial.write_bytes(archive.read(inner))
                partial.replace(kmz)
    return kmz


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, help="the Atlas's national .kmz, if already downloaded")
    parser.add_argument("--out", type=Path, default=HERE, help="where to write (default: here)")
    args = parser.parse_args()

    counties = collections.defaultdict(list)
    left_out = set()
    for mark in placemarks(args.source or download(HERE / "source")):
        version = read_version(mark)
        if not version["polygons"]:
            raise SystemExit(f"No outline in {version['id']} {version['begin']}")
        if is_county(version["id"], version["name"]):
            counties[version["id"]].append(version)
        else:
            left_out.add(version["id"])

    folder = args.out / "counties"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    index = []
    for county_id in sorted(counties):
        geojson, entry = county(counties[county_id])
        (folder / f"{county_id}.geojson").write_text(compact(geojson) + "\n", encoding="utf-8")
        index.append(entry)
    # One county a line, so a change shows up as a readable diff.
    lines = ",\n".join(compact(entry) for entry in index)
    (args.out / "index.json").write_text(f'{{"surveyEnd":"{SURVEY_END}","counties":[\n{lines}\n]}}\n', encoding="utf-8")
    print(f"{len(index)} counties, {sum(e['versions'] for e in index)} versions; "
          f"left out {len(left_out)} areas that aren't counties")
    return 0


if __name__ == "__main__":
    sys.exit(main())

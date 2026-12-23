#!/usr/bin/env python3
"""Build one GeoJSON file per US county, and one per state or territory,
holding every version of its boundary, from the Newberry Library's Atlas of
Historical County Boundaries.

    python3 build.py    # downloads the Atlas's files once, to source/

Writes counties/<id>.geojson and index.json, and states/<id>.geojson and
states.json. Needs only Python itself.

The sources are the Atlas's national files, simplified by the Newberry to 0.001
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
SOURCE_URL = "https://publications.newberry.org/ahcb/downloads/kmz/"
COUNTIES = "US_HistCounties_Gen001"
STATES = "US_HistStateTerr_Gen001"
# Alaska's coast has so many islands that it's taken from the next simpler
# file (0.01 degrees); it has no border with another state to keep in step.
STATES_SIMPLER = "US_HistStateTerr_Gen01"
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
    return {"id": fields["ID"], "name": fields["NAME"], "fips": fields.get("FIPS"),
            "state": fields.get("STATE_TERR"), "fullName": fields.get("FULL_NAME"), "change": fields["CHANGE"],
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


def box(versions: list) -> list:
    points = [p for v in versions for polygon in v["polygons"] for p in polygon[0]]
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    return [min(lons), min(lats), max(lons), max(lats)]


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
    entry = {"id": last["id"], "name": name, "state": last["state"],
             "begin": versions[0]["begin"], "versions": len(versions),
             "bbox": box(versions)}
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


# What a state was before it was one, by the end of the Atlas's ID.
EARLIER_STAGES = ("terr", "republic", "dept", "district", "annexation", "uft")


def state_id(atlas_id: str, states: set) -> str:
    """The file an area belongs in. A state's file also holds what it was
    before under the same name: "ia_terr" and "ia_state" are both "ia".
    Louisiana is the exception: the Louisiana Territory became Missouri, and
    the state was Orleans Territory. So is the leftover part of Wisconsin
    Territory, which existed beside the state."""
    prefix, _, stage = atlas_id.partition("_")
    if f"{prefix}_state" in states and (stage == "state" or (stage in EARLIER_STAGES and prefix != "la")):
        return prefix
    return atlas_id


def state(file_id: str, versions: list) -> tuple:
    """One state or territory's GeoJSON and its line in the index."""
    versions = sorted(versions, key=lambda v: v["begin"])
    last = versions[-1]
    name = last["fullName"]
    features = []
    for v in versions:
        span = {"begin": v["begin"]}
        if v["end"] != SURVEY_END:
            span["end"] = v["end"]
        features.append({
            "type": "Feature",
            "properties": {"name": name, "timespan": span, "nameThen": v["fullName"],
                           "change": v["change"], "citation": v["citation"]},
            "geometry": {"type": "MultiPolygon", "coordinates": v["polygons"]},
        })
    entry = {"id": file_id, "name": name, "begin": versions[0]["begin"],
             "versions": len(versions), "bbox": box(versions)}
    if last["end"] != SURVEY_END:
        entry["end"] = last["end"]
    if other := [n for n in dict.fromkeys(v["fullName"] for v in versions) if n != name]:
        entry["otherNames"] = other
    return {"type": "FeatureCollection", "features": features}, entry


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def download(name: str) -> Path:
    folder = HERE / "source"
    folder.mkdir(exist_ok=True)
    kmz = folder / f"{name}.kmz"
    if not kmz.exists():
        url = f"{SOURCE_URL}{name}_KMZ.zip"
        print("Downloading", url, flush=True)
        with urllib.request.urlopen(url) as reply:
            with zipfile.ZipFile(io.BytesIO(reply.read())) as archive:
                inner = next(n for n in archive.namelist() if n.lower().endswith(".kmz"))
                partial = kmz.with_suffix(".part")
                partial.write_bytes(archive.read(inner))
                partial.replace(kmz)
    return kmz


def read(kmz: Path):
    for mark in placemarks(kmz):
        version = read_version(mark)
        if not version["polygons"]:
            raise SystemExit(f"No outline in {version['id']} {version['begin']}")
        yield version


def write(out: Path, folder_name: str, index_name: str, areas: list) -> None:
    folder = out / folder_name
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for geojson, entry in areas:
        (folder / f"{entry['id']}.geojson").write_text(compact(geojson) + "\n", encoding="utf-8")
    # One area a line, so a change shows up as a readable diff.
    lines = ",\n".join(compact(entry) for _, entry in areas)
    (out / index_name).write_text(f'{{"surveyEnd":"{SURVEY_END}","{folder_name}":[\n{lines}\n]}}\n', encoding="utf-8")
    print(f"{len(areas)} {folder_name}, {sum(e['versions'] for _, e in areas)} versions", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=HERE, help="where to write (default: here)")
    args = parser.parse_args()

    counties = collections.defaultdict(list)
    left_out = set()
    for version in read(download(COUNTIES)):
        if is_county(version["id"], version["name"]):
            counties[version["id"]].append(version)
        else:
            left_out.add(version["id"])
    write(args.out, "counties", "index.json", [county(counties[i]) for i in sorted(counties)])
    print(f"left out {len(left_out)} areas that aren't counties")

    versions = [v for v in read(download(STATES)) if not v["id"].startswith("ak_")]
    versions += [v for v in read(download(STATES_SIMPLER)) if v["id"].startswith("ak_")]
    ids = {v["id"] for v in versions}
    states = collections.defaultdict(list)
    for version in versions:
        states[state_id(version["id"], ids)].append(version)
    write(args.out, "states", "states.json", [state(i, states[i]) for i in sorted(states)])
    return 0


if __name__ == "__main__":
    sys.exit(main())

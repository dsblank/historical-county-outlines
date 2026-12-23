"""python3 -m unittest"""
import unittest

import build


def mark(name="CASS", county_id="gas_bartow", begin="1832-12-03", end="1861-12-05",
         ring="0,0 0,1 1,1 1,0 0,0", state="Georgia", change=b"CASS created"):
    return (f'<Placemark><SimpleData name="NAME"><![CDATA[{name}]]></SimpleData>'
            f'<SimpleData name="ID">{county_id}</SimpleData><SimpleData name="STATE_TERR">{state}</SimpleData>'
            f'<SimpleData name="FIPS">13015</SimpleData><SimpleData name="CITATION">(Acts &amp; Laws)</SimpleData>'
            '<SimpleData name="CHANGE">').encode() + change + (
            f'</SimpleData><begin>{begin}</begin><end>{end}</end><Polygon><outerBoundaryIs><LinearRing>'
            f'<coordinates>{ring}</coordinates></LinearRing></outerBoundaryIs></Polygon>').encode()


class BuildTest(unittest.TestCase):
    def test_a_renamed_county_is_one_county(self):
        old = build.read_version(mark())
        new = build.read_version(mark(name="BARTOW", begin="1861-12-06", end="2000-12-31"))
        geojson, entry = build.county([new, old])
        self.assertEqual([f["properties"]["name"] for f in geojson["features"]], ["Bartow, Georgia"] * 2)
        self.assertEqual([f["properties"]["nameThen"] for f in geojson["features"]], ["Cass", "Bartow"])
        self.assertEqual(entry["otherNames"], ["Cass"])

    def test_a_county_that_still_exists_has_no_end(self):
        old = build.read_version(mark())
        new = build.read_version(mark(begin="1861-12-06", end="2000-12-31"))
        geojson, entry = build.county([old, new])
        self.assertEqual([f["properties"]["timespan"] for f in geojson["features"]],
                         [{"begin": "1832-12-03", "end": "1861-12-05"}, {"begin": "1861-12-06"}])
        self.assertNotIn("end", entry)
        self.assertEqual(build.county([old])[1]["end"], "1861-12-05")

    def test_outer_rings_run_counterclockwise(self):
        ring = build.read_version(mark())["polygons"][0][0]
        self.assertGreater(build.signed_area(ring), 0)

    def test_windows_text_and_entities_are_read(self):
        version = build.read_version(mark(change=b"from DO\xd1A ANA"))
        self.assertEqual(version["change"], "from DO\u00d1A ANA")
        self.assertEqual(version["citation"], "(Acts & Laws)")

    def test_what_is_not_a_county(self):
        self.assertTrue(build.is_county("gas_bartow", "BARTOW"))
        self.assertFalse(build.is_county("als_nca10", "AL NCA 10"))
        self.assertFalse(build.is_county("dkt", "Dakota Terr."))

    def test_a_territory_and_the_state_it_became_are_one(self):
        ids = {"ia_terr", "ia_state", "la_terr", "la_state", "dk_terr", "wi_state", "wi_terrdefacto", "or_country", "or_state"}
        self.assertEqual({i: build.state_id(i, ids) for i in ids},
                         {"ia_terr": "ia", "ia_state": "ia", "la_terr": "la_terr", "la_state": "la", "dk_terr": "dk_terr",
                          "wi_state": "wi", "wi_terrdefacto": "wi_terrdefacto", "or_country": "or_country", "or_state": "or"})

    def test_a_state_is_named_for_what_it_is_now(self):
        def version(full_name, begin, end):
            raw = mark(begin=begin, end=end).replace(
                b"<SimpleData name=\"CITATION\">", f'<SimpleData name="FULL_NAME">{full_name}</SimpleData><SimpleData name="CITATION">'.encode())
            return build.read_version(raw)
        geojson, entry = build.state("ia", [version("Iowa", "1846-12-28", "2000-12-31"),
                                            version("Iowa Territory", "1838-07-03", "1846-12-27")])
        self.assertEqual([(f["properties"]["name"], f["properties"]["nameThen"]) for f in geojson["features"]],
                         [("Iowa", "Iowa Territory"), ("Iowa", "Iowa")])
        self.assertEqual((entry["begin"], entry["otherNames"], "end" in entry), ("1838-07-03", ["Iowa Territory"], False))

    def test_names(self):
        for atlas, plain in {"ST. MARY'S (ext)": "St. Mary's (extinct)", "O'BRIEN": "O'Brien",
                             "MCCORMICK": "McCormick", "McKINLEY": "McKinley", "DEKALB": "DeKalb",
                             "LAKE OF THE WOODS": "Lake of the Woods", "Norfolk (IC)": "Norfolk (city)",
                             "GREELEY (Dak Terr)": "Greeley", "MILLER (orig., ext)": "Miller (original, extinct)",
                             "St. Luke P.": "St. Luke Parish", "ADAMS New Pur.": "Adams New Purchase",
                             "L'EAU QUI COURT": "L'Eau qui Court", "Camden Dist.": "Camden District"}.items():
            self.assertEqual(build.place_name(atlas), plain)


if __name__ == "__main__":
    unittest.main()

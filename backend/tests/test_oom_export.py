"""GPKG a CRT pro OpenOrienteering Mapper.

Spuštění (z adresáře backend/):  python -m unittest tests.test_oom_export -v
"""
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

import geopandas as gpd
from shapely.geometry import LineString, Point, box

from app.core.exporter import OomCollector, filter_gpkg
from app.core.oom_mapping import resolve_layer, write_crt

ROOT = Path(__file__).parents[1]
SETS = {"isom": ("OMapMaker-OpenOrienteeringMapper_10_000.crt", "symbols10.xml", 10_000),
        "issprom": ("OMapMaker-OpenOrienteeringMapper_4_000.crt", "symbols4.xml", 4_000)}
# Znaky, které sada v OOM nemá: zůstanou s importním symbolem
# (505b je jen černý okraj cesty v PNG, do GPKG nejde)
WITHOUT_RULE = {"isom": {"511P"}, "issprom": {"505b", "511P", "512-3", "523", "533", "715"}}


def rules(name):
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return dict(reversed(re.split(r"\s+Layer = ", line)) for line in lines if line.strip())


class OomExport(unittest.TestCase):
    def test_crt_files_are_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            for std, (name, _, _) in SETS.items():
                path = os.path.join(tmp, name)
                write_crt(std, path)
                self.assertEqual(Path(path).read_text(encoding="utf-8").split(),
                                 (ROOT / name).read_text(encoding="utf-8").split())

    def test_every_symbol_has_a_rule(self):
        for std, (name, xml, _) in SETS.items():
            known = rules(name)
            keys = re.findall(r'<symbol[^>]*\bid="(sym[^"]+)"', (ROOT / xml).read_text(encoding="utf-8"))
            self.assertGreater(len(keys), 100)
            missing = {k[3:] for k in keys for kind in ("Line", "Polygon")
                       if resolve_layer(k, kind, std)[0] not in known}
            self.assertEqual(missing, WITHOUT_RULE[std] & {k[3:] for k in keys})

    def test_layers_match_and_extent_has_margin(self):
        for std, (name, _, scale) in SETS.items():
            col = OomCollector("EPSG:5514", scale=scale)
            for key, geom in (("sym109", [Point(0, 0), Point(50, 80)]), ("sym101", [LineString([(0, 0), (9, 9)])]),
                              ("sym521", [box(0, 0, 9, 9)])):
                col.collect(key, gpd.GeoDataFrame(geometry=geom, crs="EPSG:5514"))
            with tempfile.TemporaryDirectory() as tmp:
                full, part = os.path.join(tmp, "a.gpkg"), os.path.join(tmp, "b.gpkg")
                col.export(full)
                filter_gpkg(full, part, ["109"])
                for path, count in ((full, 3), (part, 1)):
                    con = sqlite3.connect(path)
                    rows = con.execute("SELECT table_name, min_x, min_y, max_x, max_y FROM gpkg_contents").fetchall()
                    con.close()
                    self.assertEqual(len(rows), count)
                    self.assertTrue({r[0] for r in rows} <= set(rules(name)))
                    for _, x0, y0, x1, y1 in rows:
                        self.assertTrue(x0 < -1 and y0 < -1 and x1 > 10 and y1 > 10)


if __name__ == "__main__":
    unittest.main()

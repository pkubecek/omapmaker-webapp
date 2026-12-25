"""Terén pod hladinou moře a chybějící model povrchu (DMP).

Spuštění (z adresáře backend/):  python -m unittest discover -s tests -v
Síť není potřeba — OSM se nahrazuje prázdnou odpovědí.
"""
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("PNG_DPI", "100")   # čte se při importu rendereru

import laspy
import numpy as np
from osmnx._errors import InsufficientResponseError
from pyproj import CRS

from app.core import pipeline
from app.core.processor import has_surface_points, vegetation_height_grid
from app.core.renderer import find_slope_lines, generate_contour_layers

X0, Y0, SIZE = 150_000.0, 480_000.0, 240   # Nizozemsko, EPSG:28992


def terrain(x, y, base):
    """Kopec 12 m a jáma 9 m na rovině ve výšce `base`."""
    dx, dy = x - X0, y - Y0
    hill = 12 * np.exp(-((dx - 70) ** 2 + (dy - 120) ** 2) / (2 * 25 ** 2))
    pit = 9 * np.exp(-((dx - 175) ** 2 + (dy - 120) ** 2) / (2 * 20 ** 2))
    return base + hill - pit


def write_laz(path, base, ground=True, trees=False):
    gx, gy = np.meshgrid(np.arange(0.5, SIZE), np.arange(0.5, SIZE))
    x, y = X0 + gx.ravel(), Y0 + gy.ravel()
    z = terrain(x, y, base)
    parts = []
    if ground:
        parts.append((x, y, z, np.full(len(x), 2)))
    if trees:      # les v severní polovině, jinde povrch = terén
        h = np.where(gy.ravel() > SIZE / 2, 18.0, 0.0)
        parts.append((x + 0.2, y + 0.2, z + h, np.full(len(x), 5)))
    cols = [np.concatenate(c) for c in zip(*parts)]
    hdr = laspy.LasHeader(point_format=6, version="1.4")
    hdr.offsets, hdr.scales = [X0, Y0, 0], [0.01, 0.01, 0.01]
    hdr.add_crs(CRS.from_epsg(28992))
    las = laspy.LasData(hdr)
    las.x, las.y, las.z = cols[:3]
    las.classification = cols[3].astype(np.uint8)
    las.write(path)
    return path


class GridBelowSeaLevel(unittest.TestCase):
    """Posun celého terénu o násobek intervalu nesmí změnit výsledek."""

    @classmethod
    def setUpClass(cls):
        xs, ys = X0 + np.arange(0, SIZE, 1.0), Y0 + np.arange(0, SIZE, 1.0)
        cls.gx, cls.gy = np.meshgrid(xs, ys, indexing="ij")

    def layers(self, base):
        dem = terrain(self.gx, self.gy, base)
        return dem, generate_contour_layers(self.gx, self.gy, dem, interval=5, scale=15_000)

    def test_contours_and_slope_lines(self):
        for base in (-20.0, 0.0):
            dem_hi, hi = self.layers(200.0 + base)
            dem_lo, lo = self.layers(base)
            for key in hi:
                self.assertEqual(len(hi[key]), len(lo[key]), f"{key} při {base} m")
            self.assertGreater(sum(len(v) for v in lo.values()), 2)
            n_hi, n_lo = (len(find_slope_lines(c, self.gx, self.gy, d, scale=15_000))
                          for c, d in ((hi, dem_hi), (lo, dem_lo)))
            self.assertGreater(n_hi, 0)
            self.assertEqual(n_hi, n_lo)

    def test_nodata_stays_empty(self):
        dem = terrain(self.gx, self.gy, -20.0)
        dem[:120] = np.nan          # západní půlka bez dat
        for gdf in generate_contour_layers(self.gx, self.gy, dem, interval=5, scale=15_000).values():
            if not gdf.empty:
                self.assertGreaterEqual(gdf.total_bounds[0], X0 + 117)

    def test_rocks(self):
        from app.core.rocks import rock_layers
        lengths = []
        for base in (-60.0, 200.0):
            dem = np.where(self.gx > X0 + 120, base + 30.0, base)
            rocks = rock_layers(dem, X0, Y0, 45)
            self.assertEqual(set(rocks.sym_key), {"sym201"})
            lengths.append(rocks.length.sum())
        self.assertGreater(lengths[1], 0)
        self.assertAlmostEqual(lengths[0], lengths[1], delta=lengths[1] * 0.01)


class BuildingsInSurface(unittest.TestCase):
    """Okraj střechy nesmí vypadat jako porost; skutečný les zůstane."""

    def height(self, building):
        n, xs = 120, np.arange(120) + 0.5
        x, y = (v.ravel() for v in np.meshgrid(xs, xs, indexing="ij"))
        roof = (x > 40) & (x < 60) & (y > 40) & (y < 60)
        edge = (x > 38) & (x < 62) & (y > 38) & (y < 62) & ~roof
        z = np.select([roof, edge, y > 100], [8.0, 2.0, 15.0], 0.0)
        pts = np.column_stack([x, y, z, roof * float(building)])
        return vegetation_height_grid(np.zeros((n, n)), (0.5, n - 0.5, 0.5, n - 0.5), 1.0, 1.0, 10_000,
                                      dsm_points=pts)[0]

    def test_building_is_not_vegetation(self):
        before, after = self.height(False), self.height(True)
        self.assertGreater(before[50, 50], 7)
        self.assertEqual(after[30:70, 30:70].max(), 0)
        np.testing.assert_array_equal(after[:, 90:], before[:, 90:])
        self.assertGreater(after[:, 105:].min(), 14)


class Pipeline(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def path(self, name):
        return os.path.join(self.dir, name)

    def run_map(self, dtm, dsm):
        """Vrátí (výsledek, sloučené vrstvy dlaždic)."""
        seen = {}
        orig = pipeline._merge_tile_results

        def spy(tiles):
            seen.update(orig(tiles))
            return dict(seen)

        no_osm = mock.Mock(side_effect=InsufficientResponseError("test"))
        with mock.patch.object(pipeline, "_merge_tile_results", spy), \
             mock.patch.object(pipeline.ox, "features_from_bbox", no_osm):
            res = pipeline.run_pipeline("test", {"scale": 10000, "contour_interval": 5},
                                        {"dtm": dtm, "dsm": dsm}, self.dir, lambda p, m: None)
        self.assertTrue(os.path.exists(res["png_path"]))
        return res, seen

    @staticmethod
    def n_contours(merged):
        return sum(len(v) for v in merged["contour_layers"].values())

    def test_polder_with_surface(self):
        dtm = write_laz(self.path("dtm.laz"), -20.0)
        dsm = write_laz(self.path("dsm.laz"), -20.0, trees=True)
        res, merged = self.run_map(dtm, dsm)
        self.assertEqual(res["warnings"], [])
        self.assertGreater(self.n_contours(merged), 2)
        self.assertGreater(len(merged["slope_lines"]), 0)
        self.assertFalse(merged["gdf_vegetation"].empty)

    def test_terrain_only(self):
        """Jen terén: žádná falešná louka, mapa se dokončí a upozorní."""
        dtm = write_laz(self.path("dtm.laz"), 300.0)
        for dsm in ("", dtm, self.path("neexistuje.laz")):
            with self.subTest(dsm=os.path.basename(dsm)):
                res, merged = self.run_map(dtm, dsm)
                self.assertEqual(res["warnings"], [pipeline.WARN_NO_DSM])
                self.assertTrue(merged["gdf_vegetation"].empty)
                self.assertGreater(self.n_contours(merged), 2)

    def test_surface_elsewhere(self):
        """DMP z jiného místa se nesmí tvářit jako holá pláň."""
        global X0
        dtm = write_laz(self.path("dtm.laz"), 300.0)
        X0 += 50_000
        try:
            dsm = write_laz(self.path("dsm.laz"), 300.0, trees=True)
        finally:
            X0 -= 50_000
        res, merged = self.run_map(dtm, dsm)
        self.assertEqual(res["warnings"], [pipeline.WARN_NO_DSM])
        self.assertTrue(merged["gdf_vegetation"].empty)

    def test_one_full_cloud(self):
        """Jedno úplné mračno (terén i stromy) slouží jako DMR i DMP."""
        full = write_laz(self.path("full.laz"), 300.0, trees=True)
        ground = write_laz(self.path("ground.laz"), 300.0)
        self.assertTrue(has_surface_points(full))
        self.assertFalse(has_surface_points(ground))
        res, merged = self.run_map(full, full)
        self.assertEqual(res["warnings"], [])
        self.assertFalse(merged["gdf_vegetation"].empty)


if __name__ == "__main__":
    unittest.main()

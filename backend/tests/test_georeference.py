"""Georeference PNG: world file musí sedět na nakreslenou mapu a GIS musí poznat souřadnicový systém."""
import os
import tempfile
import unittest
import zipfile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import rasterio
from pyproj import CRS
from scipy import ndimage

from app.core import renderer
from app.routes.jobs import _write_png_zip

EXTENT = (-700123.4, -698321.7, -1050987.3, -1049555.1)
DPI = 300


class GeoreferenceTest(unittest.TestCase):
    def draw(self, folder, paper, scale, crs="EPSG:5514"):
        """Mapa se značkami na známých souřadnicích; vrátí cestu k PNG a ty souřadnice."""
        fig, ax, extent = renderer.setup_map_figure(EXTENT, paper, scale)
        minx, maxx, miny, maxy = extent
        points = [(minx + (maxx - minx) * u, miny + (maxy - miny) * v)
                  for u, v in ((.02, .03), (.97, .04), (.5, .5), (.03, .96), (.98, .97))]
        half = 6 * 0.0254 * scale / DPI
        for x, y in points:
            ax.add_patch(plt.Rectangle((x - half, y - half), 2 * half, 2 * half, color="k", lw=0, snap=False))
        plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
        path = os.path.join(folder, "abc_OMap.png")
        fig.savefig(path, dpi=DPI)
        size = tuple(fig.get_size_inches())
        plt.close(fig)
        renderer.write_georeference(path, extent, size, crs, dpi=DPI)
        return path, points

    def test_position(self):
        for paper in ("A4 (Landscape)", "A4 (Portrait)", "A3 (Landscape)", "A3 (Portrait)", "Data Extent"):
            for scale in (4_000, 10_000, 15_000):
                with self.subTest(paper=paper, scale=scale), tempfile.TemporaryDirectory() as folder:
                    path, points = self.draw(folder, paper, scale)
                    with rasterio.open(path) as src:
                        dark = 255.0 - src.read(1)
                        labels, n = ndimage.label(dark > 20)
                        marks = [src.xy(r, c) for r, c in
                                 ndimage.center_of_mass(dark, labels, range(1, n + 1))]
                    pixel = 0.0254 * scale / DPI
                    for x, y in points:
                        error = min(max(abs(mx - x), abs(my - y)) for mx, my in marks) / pixel
                        self.assertLess(error, 0.3, f"odchylka {error:.2f} px")

    def test_coordinate_system_in_zip(self):
        custom = CRS.from_epsg(5514).to_wkt().replace("S-JTSK / Krovak East North", "vlastní")
        for crs in ("EPSG:5514", "EPSG:2180", "EPSG:25833", "EPSG:2056", "EPSG:31255", "EPSG:3035", custom):
            with self.subTest(crs=crs), tempfile.TemporaryDirectory() as folder:
                path, _ = self.draw(folder, "A4 (Landscape)", 15_000, crs)
                with open(path, "rb") as f:
                    before = f.read()
                renderer.write_georeference(path, EXTENT, (11.693, 8.268), crs, dpi=DPI)
                with open(path, "rb") as f:
                    self.assertEqual(before, f.read(), "georeference nesmí změnit PNG")
                archive = os.path.join(folder, "mapa.zip")
                _write_png_zip(path, archive)
                out = os.path.join(folder, "rozbaleno")
                with zipfile.ZipFile(archive) as z:
                    self.assertEqual(sorted(z.namelist()), ["OMap.pgw", "OMap.png", "OMap.png.aux.xml"])
                    z.extractall(out)
                with rasterio.open(os.path.join(out, "OMap.png")) as src:
                    self.assertFalse(src.transform.is_identity)
                    if crs.startswith("EPSG:"):
                        self.assertEqual(src.crs.to_epsg(), int(crs[5:]))
                    else:
                        self.assertTrue(src.crs.is_projected)
                    self.assertGreater(src.transform.a, 0)
                    self.assertLess(src.transform.e, 0)


if __name__ == "__main__":
    unittest.main()

"""Skály z terénu: věž jako půdorys, sráz jako čára, průchody zůstanou volné.

Spuštění (z adresáře backend/):  python -m unittest tests.test_rocks -v
"""
import unittest

import numpy as np
from scipy.ndimage import gaussian_filter
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from app.core.rocks import rock_layers

X0, Y0, N = 1000.0, 2000.0, 200
I, J = np.meshgrid(np.arange(N), np.arange(N), indexing="ij")


def soft(z):
    return gaussian_filter(z.astype(float), 0.5)


def layers(z, **kw):
    g = rock_layers(z, X0, Y0, **kw)
    return {k: list(g.geometry[g.sym_key == k]) for k in ("sym201", "sym202", "sym206")}


def right_side_drop(z, line):
    """O kolik je terén 6 m vlevo od čáry výš než 6 m vpravo (uprostřed čáry)."""
    s = line.length / 2
    a, b = line.interpolate(s - 1), line.interpolate(s + 1)
    t = np.array([b.x - a.x, b.y - a.y]) / np.hypot(b.x - a.x, b.y - a.y)
    p, n = line.interpolate(s), np.array([t[1], -t[0]])
    at = lambda q: z[int(round(q[0] - X0)), int(round(q[1] - Y0))]
    c = np.array([p.x, p.y])
    return at(c - 6 * n) - at(c + 6 * n)


class Rocks(unittest.TestCase):
    def test_cliff_is_one_line_downhill_right(self):
        for sign in (1, -1):
            z = soft(np.where(I * sign > 100 * sign, 12.0, 0.0))
            for base in (-60.0, 200.0):
                r = layers(z + base)
                self.assertEqual((len(r["sym201"]), len(r["sym202"]), len(r["sym206"])), (1, 0, 0))
                line = r["sym201"][0]
                self.assertGreater(line.length, 180)
                self.assertLess(np.abs(np.array(line.coords)[:, 0] - X0 - 100).max(), 3)
                self.assertGreater(right_side_drop(z, line), 10)

    def test_low_cliff(self):
        r = layers(soft(np.where(I > 100, 2.2, 0.0)), threshold_deg=35)
        self.assertEqual((len(r["sym201"]), len(r["sym202"])), (0, 1))

    def test_tower_is_drawn_in_plan(self):
        r = layers(soft(np.where((abs(I - 100) <= 12) & (abs(J - 90) <= 7), 15.0, 0.0)))
        self.assertEqual((len(r["sym206"]), len(r["sym201"])), (1, 0))
        t = r["sym206"][0]
        self.assertAlmostEqual(t.area, 25 * 15, delta=70)
        self.assertTrue(t.contains(Point(X0 + 100, Y0 + 90)))

    def test_passage_between_towers_stays_open(self):
        for width in (2, 3, 6):
            z = np.where((abs(I - 100) <= 30) & (abs(J - 100) <= 12), 15.0, 0.0)
            z[(I > 100 - width) & (I <= 100)] = 0.0
            r = layers(soft(z))
            self.assertEqual(len(r["sym206"]), 2, width)
            a, b = r["sym206"]
            self.assertGreaterEqual(a.distance(b), 3.5, width)       # 0,3 mm na mapě
            way = LineString([(X0 + 100.5 - width / 2, Y0 + 60), (X0 + 100.5 - width / 2, Y0 + 140)])
            self.assertFalse(any(way.intersects(t) for t in r["sym206"]), width)

    def test_hill_and_plateau_are_not_towers(self):
        hill = 30 * np.exp(-((I - 100) ** 2 + (J - 100) ** 2) / (2 * 25 ** 2))
        self.assertEqual(sum(map(len, layers(hill).values())), 0)
        r = layers(soft(np.where((abs(I - 100) <= 50) & (abs(J - 100) <= 50), 15.0, 0.0)))
        self.assertEqual(len(r["sym206"]), 0)                        # stolová hora: jen srázy okolo
        self.assertGreater(sum(l.length for l in r["sym201"]), 330)

    def test_quarry_wall_is_a_line(self):
        """Lom: stěna kolem dokola jámy, na jednom místě s lavicí."""
        pit = (abs(I - 100) <= 60) & (abs(J - 100) <= 45)
        bench = pit & (J > 110)
        r = layers(soft(np.where(bench, 12.0, np.where(pit, 0.0, 25.0))))
        self.assertEqual(len(r["sym206"]), 0)
        self.assertGreater(sum(l.length for l in r["sym201"]), 400)

    def test_ribs_joined_to_slope_are_drawn_in_plan(self):
        """Skalní město na okraji plošiny: žebra vybíhající do údolí jsou plochy."""
        z = np.where(J > 110, 20.0, 0.0)
        for c in range(20, 190, 24):
            z[(abs(I - c) <= 6) & (J > 70)] = 20.0
        r = layers(soft(z))
        rock = unary_union(r["sym206"])
        for c in range(44, 160, 24):
            self.assertTrue(rock.contains(Point(X0 + c, Y0 + 85)), c)              # žebro
            self.assertFalse(rock.intersects(Point(X0 + c + 12, Y0 + 85)), c)      # rokle
        self.assertFalse(rock.intersects(Point(X0 + 100, Y0 + 160)))               # plošina

    def test_enclosed_yard_stays_open(self):
        """Dvorek uvnitř skalního bloku nesmí zčernat."""
        z = np.where((abs(I - 100) <= 19) & (abs(J - 100) <= 19), 18.0, 0.0)
        z[(abs(I - 100) <= 7) & (abs(J - 100) <= 7)] = 0.0
        r = layers(soft(z))
        rock = unary_union(r["sym206"])
        self.assertFalse(rock.intersects(Point(X0 + 100, Y0 + 100)))
        self.assertTrue(rock.contains(Point(X0 + 87, Y0 + 100)))

    def test_edge_of_data_is_not_a_cliff(self):
        z = np.full((N, N), 300.0) + 0.1 * I
        z[:60] = np.nan
        self.assertEqual(sum(map(len, layers(z).values())), 0)
        self.assertTrue(rock_layers(np.full((50, 50), np.nan), 0, 0).empty)


if __name__ == "__main__":
    unittest.main()

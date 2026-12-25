"""Velikosti mapových znaků: každý znak se vykreslí a změří v milimetrech.

Očekávané hodnoty jsou opsané přímo z norem (ISOM 2017-2, ISSprOM 2019-2 rev. 6),
nezávisle na tools/build_symbols.py. ISOM je kótovaný pro 1:15 000; mapa
1:10 000 má mít všechno 1,5× větší.

Spuštění (z adresáře backend/):  python -m unittest discover -s tests -v
"""
import os
import re
import sys
import unittest

import matplotlib
matplotlib.use("Agg")
import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, Point, box

BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(BACKEND, "tools"))

import build_symbols
from app.core.symbols import SymbolLibrary, plot_symbol

PX = 100              # pixelů na mm
W, H = 14.0, 10.0     # velikost zkušebního okénka v mm

LIBS = {scale: SymbolLibrary(os.path.join(BACKEND, f"symbols{name}.xml"))
        for scale, name in ((15_000, "15"), (10_000, "10"), (4_000, "4"))}
#          měřítko: (norma, zvětšení proti normě)
SCALES = {15_000: ("isom", 1.0), 10_000: ("isom", 1.5), 4_000: ("sprint", 1.0)}

# Bodové znaky: vnější rozměr šířka × výška
POINTS = {
    "isom": {
        "109": (0.5, 0.5), "110": (0.4, 0.8), "111": (0.8, 0.4), "112": (0.7, 0.8),
        "115": (0.9, 0.779), "203-1": (0.7, 0.8), "203-2": (0.7, 0.8), "204": (0.4, 0.4),
        "205": (0.6, 0.6), "207": (0.8, 0.693), "303": (0.7, 0.8), "311": (0.8, 0.8),
        "312": (0.9, 0.45), "417b": (0.9, 0.9), "418a": (0.6, 0.6), "419": (0.9, 0.9),
        "511P": (0.8, 0.8), "519": (0.78, 1.0), "523": (0.8, 0.8), "524a": (1.4, 1.4),
        "524b": (0.8, 0.8), "525": (1.0, 1.0), "526a": (0.8, 0.8), "526b": (0.14, 0.14),
        "527": (0.9, 0.9), "530": (0.8, 0.8), "531": (0.8, 0.8), "603": (0.3, 0.3),
        "702": (0.6, 2.5), "703": (5.35, 5.35), "706a": (6.35, 6.35), "706b": (4.35, 4.35),
        "712": (4.0, 4.0),
    },
    "sprint": {
        "109": (0.75, 0.75), "110": (0.6, 1.2), "111": (1.2, 0.6), "112": (1.1, 1.25),
        "115": (1.35, 1.169), "203-1": (1.1, 1.25), "204": (0.6, 0.6), "205": (0.9, 0.9),
        "207": (1.2, 1.039), "303": (1.1, 1.25), "311": (0.9, 0.9), "312": (1.2, 0.6),
        "417b": (1.2, 1.2), "418a": (0.8, 0.8), "419": (1.2, 1.2), "511P": (0.8, 0.8),
        "522-1": (0.5, 0.5), "524a": (2.1, 2.1), "524b": (1.2, 1.2), "525": (1.5, 1.5),
        "526a": (1.0, 1.0), "526b": (0.2, 0.2), "527": (1.5, 1.5), "530": (1.0, 1.0),
        "531": (1.2, 1.2), "702": (0.6, 2.5), "703": (6.35, 6.35), "706a": (5.35, 5.35),
        "706b": (7.35, 7.35), "715": (6.35, 6.35),
    },
}

# Čáry: tloušťka a případně čárkování (čárka, mezera, …)
LINES = {
    "isom": {
        "101": (0.14,), "102": (0.25,), "103": (0.10, 2.0, 0.2), "105-1a": (0.18,),
        "106": (0.18,), "107": (0.25,), "304": (0.30,), "305": (0.18,),
        "306": (0.18, 1.25, 0.25), "408l": (0.30,), "415": (0.10,), "216l": (0.10,),
        "416l": (0.14, 0.3, 0.2), "502a": (0.58,), "502b": (0.30,), "503": (0.35,),
        "504": (0.35, 3.0, 0.25), "505": (0.25, 2.0, 0.25), "506": (0.18, 1.0, 0.25),
        "507": (0.18, 1.0, 0.25, 1.0, 0.8), "508": (0.14, 2.0, 0.25), "509a": (0.45,),
        "512": (0.18,), "513-1a": (0.14,), "515a": (0.25,), "601": (0.12,), "705": (0.35,),
        "707": (0.35, 2.0, 0.5), "708": (0.7,),
    },
    "sprint": {
        "101": (0.21,), "102": (0.30,), "103": (0.15, 3.0, 0.3), "105-1a": (0.27,),
        "107": (0.37,), "305": (0.21,), "306": (0.21, 1.87, 0.37), "408l": (0.4,),
        "410l": (0.4,), "415": (0.15,), "501-1": (0.10,), "501-2": (0.10, 0.7, 0.2),
        "505b": (0.12, 2.0, 0.25), "506": (0.27, 1.5, 0.37), "507": (0.27, 1.5, 0.37, 1.5, 1.5),
        "508": (0.21, 4.5, 0.75), "509a": (0.45,), "509-2": (0.30,), "512-2": (0.20, 0.25, 0.2),
        "513-1a": (0.21,), "515a": (0.4,), "601": (0.14,), "705": (0.35,),
        "707": (0.35, 2.0, 0.75), "708": (1.0,),
    },
}

# Srázy a ploty: tloušťka čáry, dosah příčky od osy (kolmo), tloušťka a rozteč příček
S60 = np.sin(np.radians(60))
TICKS = {
    "isom": {"104": (0.18, 0.49, 0.14, 0.5), "201": (0.35, 0.575, 0.12, 0.5),
             "202": (0.25, 0.525, 0.12, 0.5)},
    "sprint": {"104": (0.27, 0.75, 0.21, 0.75), "201": (0.50, 0.75, 0.18, 0.75),
               "202": (0.30, 0.75, 0.18, 0.75)},
}

# Tečky podél čáry a v ploše: průměr, rozteč osa–osa
LINE_DOTS = {
    "isom": {"105-1b": (0.45, 2.0), "108": (0.25, 0.45), "309": (0.25, 0.45),
             "513-1b": (0.4, 2.0)},
    "sprint": {"105-1b": (0.7, 3.75), "108": (0.37, 0.6), "309": (0.37, 0.6),
               "416l": (0.25, 0.6), "513-1b": (0.6, 3.75)},
}
GRID_DOTS = {
    "isom": {"213": (0.16, 0.45), "402": (0.4, 0.7), "404": (0.5, 0.8),
             "412a": (0.2, 0.8), "413": (0.45, 0.8)},
    "sprint": {"213": (0.18, 0.5), "402": (0.6, 0.75), "404": (0.7, 1.0), "412a": (0.2, 0.8),
               "413": (0.68, 1.2), "501-3": (0.6, 0.75), "533": (0.55, 0.75)},
}
# Náhodné tečky: průměr, rozsah nejmenší rozteče, rozsah hustoty na mm²
SCATTER = {
    "isom": {"113": (0.2, 0.5, 0.6, 3, 4), "114": (0.2, 0.25, 0.38, 7, 9),
             "210": (0.2, 0.45, 0.6, 3, 4), "211": (0.2, 0.32, 0.4, 6, 8),
             "212": (0.2, 0.25, 0.32, 10, 12)},
    "sprint": {"113": (0.3, 0.5, 0.8, 1.5, 3), "210": (0.25, 0.5, 0.8, 1.5, 3)},
}
# Šrafy: tloušťka, rozteč, úhel
HATCH = {
    "isom": {"307": (0.25, 0.5, 0), "308": (0.10, 0.3, 0), "407": (0.12, 0.84, 90),
             "409": (0.14, 0.42, 90)},
    "sprint": {"307": (0.25, 0.5, 0), "308": (0.12, 0.38, 0), "407": (0.12, 0.84, 90),
               "409": (0.14, 0.42, 90)},
}


def draw(key, scale, geom_mm, bg="white"):
    """Vykreslí znak a vrátí pokrytí 0–1 (řádky odshora), PX pixelů na mm."""
    mm = scale / 1000
    geom = gpd.GeoSeries([geom_mm]).scale(mm, mm, origin=(0, 0))
    fig = plt.figure(figsize=(W / 25.4, H / 25.4), facecolor=bg)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W * mm), ax.set_ylim(0, H * mm), ax.axis("off")
    plot_symbol(ax, f"sym{key}", gpd.GeoDataFrame(geometry=geom), 5, LIBS[scale], scale=scale)
    ax.set_xlim(0, W * mm), ax.set_ylim(0, H * mm)
    fig.set_dpi(PX * 25.4)
    fig.canvas.draw()
    rgb = np.asarray(fig.canvas.buffer_rgba())[..., :3].astype(np.float32)
    plt.close(fig)
    return rgb


def coverage(rgb, ink):
    """Podíl barvy `ink` proti barvě pozadí v rohu/převládající barvě."""
    code = (rgb @ np.array([65536, 256, 1], dtype=np.float32)).astype(np.int64)[::4, ::4]
    values, counts = np.unique(code, return_counts=True)
    colors = np.column_stack([values >> 16, (values >> 8) & 255, values & 255])
    ink = np.array(matplotlib.colors.to_rgb(ink)) * 255
    far = np.abs(colors - ink).sum(axis=1) > 30
    back = colors[far][np.argmax(counts[far])]
    d = ink - back
    return np.clip(((rgb - back) @ d) / (d @ d), 0, 1)


def ink_of(key, scale):
    p = LIBS[scale].get(f"sym{key}")["props"]
    for name in ("dotcolor", "hatchcolor", "color", "facecolor", "edgecolor"):
        if p.get(name, "none") != "none":
            return p[name]


def runs(profile):
    """Délky střídajících se úseků barvy a mezer v mm (bez krajních)."""
    on = profile > 0.5
    edges = np.flatnonzero(np.diff(on.astype(int)))
    return bool(on[edges[0] + 1]), np.diff(edges) / PX


def dots_in(cov):
    """Středy (mm) a průměry (mm) samostatných teček mimo okraj."""
    lab, n = ndimage.label(cov > 0.5)
    idx = np.arange(1, n + 1)
    area = ndimage.sum(cov, lab, idx)
    full = np.bincount(lab.ravel(), minlength=n + 1)[1:]
    centers = np.array(ndimage.center_of_mass(cov, lab, idx)) / PX
    return centers, 2 * np.sqrt(np.maximum(area, full) / np.pi) / PX


def table(data):
    for scale, (norm, k) in SCALES.items():
        for key, dims in data[norm].items():
            yield scale, k, key, dims


HLINE = LineString([(1, H / 2), (W - 1, H / 2)])
AREA = box(1, 1, W - 1, H - 1)


class SymbolSizes(unittest.TestCase):
    TOL = 0.02     # mm

    def check(self, got, want, what):
        self.assertAlmostEqual(got, want, delta=self.TOL + 0.005 * want, msg=what)

    def test_points(self):
        for scale, k, key, (w, h) in table(POINTS):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, Point(W / 2, H / 2)), ink_of(key, scale))
                ys, xs = np.nonzero(cov > 0.5)
                self.check((xs.max() - xs.min() + 1) / PX, w * k, "šířka")
                self.check((ys.max() - ys.min() + 1) / PX, h * k, "výška")

    def test_line_widths_and_dashes(self):
        for scale, k, key, (width, *dash) in table(LINES):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, HLINE), ink_of(key, scale))
                # 1,2 mm od začátku (za špičkou 107), medián přes sloupce s barvou
                cols = cov[:, int((1 + 0.75 * k) * PX) + 5:-150].sum(axis=0) / PX
                self.check(np.median(cols[cols > 0.05]), width * k, "tloušťka")
                if dash:
                    first_on, r = runs(cov[int(H / 2 * PX)])
                    self.assertTrue(first_on)
                    for i, got in enumerate(r[:-1]):
                        self.check(got, dash[i % len(dash)] * k, f"úsek {i}")

    def test_ticks(self):
        for scale, k, key, (width, reach, tick, every) in table(TICKS):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, HLINE), ink_of(key, scale))
                mid = H / 2 * PX
                rows = np.flatnonzero((cov > 0.5).any(axis=1))
                self.check((mid - rows.min()) / PX, width * k / 2, "půlka čáry")
                self.check((rows.max() + 1 - mid) / PX, reach * k, "dosah příčky")
                on, r = runs(cov[int(mid + (reach * k - 0.05) * PX)])
                self.check(np.mean(r[0 if on else 1::2]), tick * k, "tloušťka příčky")
                self.check(np.mean(r[0:2 * (len(r) // 2)]) * 2, every * k, "rozteč")

    def test_fences(self):
        """Šikmé příčky 60°: tloušťka čáry, délka příčky od osy, perioda, dvojice."""
        fences = {"isom": {"516": (0.14, 0.40 + 0.07 / S60, 2.0, 0), "518": (0.25, 0.40 + 0.125 / S60, 2.5, 0.6)},
                  "sprint": {"516": (0.21, 0.75, 3.75, 0), "518": (0.40, 0.75, 3.75, 0.9)}}
        for scale, k, key, (width, length, every, pair) in table(fences):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, HLINE), ink_of(key, scale))
                mid = H / 2 * PX
                rows = np.flatnonzero((cov > 0.5).any(axis=1))
                self.check((mid - rows.min()) / PX, width * k / 2, "půlka čáry")
                self.check((rows.max() + 1 - mid) / PX, (length * S60 + 0.07 * 0.5) * k, "dosah")
                _, r = runs(np.concatenate([[0], cov[int(mid + 0.35 * k * PX)]]))
                starts = np.concatenate([[0], np.cumsum(r)])[::2]
                gaps = np.diff(starts)
                want = [pair * k, (every - pair) * k] if pair else [every * k]
                for i, got in enumerate(gaps):
                    self.check(got, want[i % len(want)], "rozteč příček")

    def test_dashed_hatch(self):
        """310 a 414: délka čárky, mezera, rozteč řad a posun o půl periody."""
        hatches = {"isom": {"310": (0.9, 0.25, 0.3, 0), "414": (1.3, 0.6, 0.85, 90)},
                   "sprint": {"310": (1.0, 0.35, 0.38, 0), "414": (2.0, 0.9, 1.3, 90)}}
        for scale, k, key, (dash, gap, cc, angle) in table(hatches):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, AREA), ink_of(key, scale))
                cov = (cov if angle == 0 else cov.T)[120:-120, 120:-120]
                lines = np.flatnonzero(cov.mean(axis=1) > 0.5 * dash / (dash + gap))
                rows = [g.mean() for g in np.split(lines, np.flatnonzero(np.diff(lines) > 1) + 1)][1:-1]
                self.check(np.mean(np.diff(rows)) / PX, cc * k, "rozteč řad")
                starts = []
                for row in rows[:2]:
                    line = cov[int(round(row))]
                    on, r = runs(line)
                    self.check(np.mean(r[0 if on else 1::2]), dash * k, "čárka")
                    self.check(np.mean(r[1 if on else 0::2]), gap * k, "mezera")
                    starts.append(np.flatnonzero(np.diff((line > 0.5).astype(int)) == 1)[0] / PX)
                period = (dash + gap) * k
                self.check((starts[1] - starts[0]) % period, period / 2, "posun řad")

    def test_slope_line_length(self):
        """Spádovka: 0,4 mm od okraje vrstevnice (ISOM), 0,75 mm celkem (ISSprOM)."""
        from app.core.renderer import find_slope_lines
        for scale, want in ((15_000, 0.47), (10_000, 0.705), (4_000, 0.645)):
            r = 6 * scale / 1000
            xs = np.linspace(-2 * r, 2 * r, 161)
            gx, gy = np.meshgrid(xs, xs, indexing="ij")
            ring = gpd.GeoDataFrame({"elev": [-5.0]}, geometry=[LineString(Point(0, 0).buffer(r).exterior.coords)])
            ticks = find_slope_lines({"base": ring}, gx, gy, np.hypot(gx, gy) / r - 6, scale=scale)
            self.assertGreater(len(ticks), 0)
            self.check(ticks.length.max() / scale * 1000, want, f"1:{scale}")

    def test_line_dots(self):
        for scale, k, key, (diam, every) in table(LINE_DOTS):
            with self.subTest(scale=scale, sym=key):
                p = LIBS[scale].get(f"sym{key}")["props"]
                cov = coverage(draw(key, scale, HLINE), p["color"])
                c, d = dots_in(cov)
                self.check(np.median(d), diam * k, "průměr")
                self.check(np.median(np.diff(np.sort(c[:, 1]))), every * k, "rozteč")

    def nearest(self, centers):
        d = np.hypot(*(centers[:, None] - centers[None]).transpose(2, 0, 1))
        np.fill_diagonal(d, np.inf)
        return d.min(axis=1)

    def test_grid_dots(self):
        for scale, k, key, (diam, cc) in table(GRID_DOTS):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, AREA, bg="#0000ff"), ink_of(key, scale))
                c, d = dots_in(cov)
                self.check(np.median(d), diam * k, "průměr")
                self.check(np.median(self.nearest(c)), cc * k, "rozteč")

    def test_scatter(self):
        for scale, k, key, (diam, cc_min, cc_max, dens_min, dens_max) in table(SCATTER):
            with self.subTest(scale=scale, sym=key):
                c, d = dots_in(coverage(draw(key, scale, AREA), ink_of(key, scale)))
                self.check(np.median(d), diam * k, "průměr")
                near = self.nearest(c)
                self.assertGreaterEqual(near.min(), cc_min * k - 0.02)
                self.assertLessEqual(np.median(near), cc_max * k + 0.02)
                density = len(c) / AREA.area * k * k
                self.assertTrue(dens_min * 0.93 <= density <= dens_max * 1.07, density)

    def test_hatch(self):
        for scale, k, key, (width, cc, angle) in table(HATCH):
            with self.subTest(scale=scale, sym=key):
                cov = coverage(draw(key, scale, AREA), ink_of(key, scale))
                cut = cov[:, int(W / 2 * PX)] if angle == 0 else cov[int(H / 2 * PX)]
                cut = cut[150:-150]
                on, r = runs(cut)
                self.check(np.mean(r[0 if on else 1::2]), width * k, "tloušťka")
                self.check(np.mean(r[:2 * (len(r) // 2)]) * 2, cc * k, "rozteč")

    def test_vineyard_hatch_visible(self):
        """Čárky 414 musí ležet NAD žlutou výplní."""
        for scale in SCALES:
            cov = coverage(draw("414", scale, AREA), ink_of("414", scale))
            self.assertGreater((cov > 0.9).sum(), 0)


class SymbolFiles(unittest.TestCase):
    def test_xml_matches_generator(self):
        for name, text in build_symbols.build_all().items():
            with open(os.path.join(BACKEND, name), encoding="utf-8") as f:
                self.assertEqual(f.read(), text, f"{name}: spusť tools/build_symbols.py")

    def test_used_symbols_exist(self):
        """Znak chybějící v XML by se kreslil výchozí modrou čarou matplotlibu."""
        used = set()
        for name in ("vector_layers.py", "renderer.py"):
            with open(os.path.join(BACKEND, "app", "core", name), encoding="utf-8") as f:
                used |= set(re.findall(r'"(sym\d[\w-]*)"', f.read()))
        sprint_only = {"sym410l", "sym501-1", "sym505-2", "sym505b", "sym509-2", "sym509-2b", "sym512-1"}
        for scale, lib in LIBS.items():
            missing = {k for k in used if not lib.has(k)} - (sprint_only if scale > 5000 else set())
            self.assertEqual(missing, set(), scale)


if __name__ == "__main__":
    unittest.main()

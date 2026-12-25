"""
core/tuning.py — podklady pro ladění parametrů u hotové mapy.

Okno s výslednou mapou přepočítává vrstevnice, skály, vegetaci a malé tvary
přímo v prohlížeči (frontend/src/tuning/), takže posouvání parametrů server nic
nestojí. Pipeline k tomu uloží dvě věci:

  <job>_tune.bin   balíček pro prohlížeč: terén, výška porostu, terén u skal a
                   kandidáti na kupky a jámy, jednotně přes celou oblast
  _tune/<i>.npz    mezivýsledky dlaždic pro server: až uživatel nastavení
                   potvrdí, přepočítají se z nich jen změněné vrstvy (retune)
                   bez nového stahování a čtení mračna

Formát balíčku: uint32 délka hlavičky (little endian), hlavička JSON, bloky dat.
Blok = {"at", "size", "type"}; data jsou zlib, vícebajtová po bajtových rovinách.
"""
import json
import os
import struct
import zlib

import numpy as np
from scipy.ndimage import binary_dilation, distance_transform_edt, map_coordinates

from .rocks import CELL as ROCK_CELL, MARGIN as ROCK_MARGIN

VERSION = 2
HEIGHT_Q = 0.02          # m, krok výšek terénu
VEG_Q = 0.125            # m; násobky 0,5 m z nastavení vyjdou přesně
VEG_NODATA = 255
SLOPE_MIN = 20.0         # nejmenší sklon skal, který jde nastavit
LARGE_AREA_KM2 = 6.0     # do ní má sprint terén po 1 m
ROCK_BLOCK = 32          # buněk; terén u skal se posílá jen v blocích kolem strmých míst
MAX_TERRAIN_CELLS = 4.5e6   # strop bodů terénu; velké oblasti mají v náhledu hrubší krok
STORE_DIR = "_tune"


# ---------------------------------------------------------------------------
# Balíček pro prohlížeč
# ---------------------------------------------------------------------------

class TuneGrids:
    """Skládá mřížky dlaždic do jedné přes celou oblast (jen jádra bez překryvu)."""

    def __init__(self, extent, scale, veg_cell):
        self.x0, self.x1, self.y0, self.y1 = extent
        area = (self.x1 - self.x0) * (self.y1 - self.y0) / 1e6
        # sprint má vrstevnice po 2–2,5 m a drobnější tvary
        self.step = 1.0 if scale <= 5_000 and area <= LARGE_AREA_KM2 else 2.0
        self.step = max(self.step, np.ceil(2 * np.sqrt(area * 1e6 / MAX_TERRAIN_CELLS)) / 2)
        self.veg_cell = max(1, round(veg_cell / 0.5)) * 0.5
        self.xs, self.ys = self._axes(self.step, 1)
        self.z = np.full((len(self.xs), len(self.ys)), np.nan, dtype=np.float32)
        self.rock_x, self.rock_y = self._axes(ROCK_CELL, 1)
        self.rock_z = np.full((len(self.rock_x), len(self.rock_y)), np.nan, dtype=np.float32)
        self.veg_x, self.veg_y = self._axes(self.veg_cell, 0, 0.5)
        self.veg = np.full((len(self.veg_x), len(self.veg_y)), VEG_NODATA, dtype=np.uint8)
        self.forest = np.zeros_like(self.veg)
        self.forms = []
        self.failed = False      # chyba u dlaždice → ladění se nenabídne

    def _axes(self, step, extra, shift=0.0):
        return tuple(a + (np.arange(int(np.ceil((b - a) / step)) + extra) + shift) * step
                     for a, b in ((self.x0, self.x1), (self.y0, self.y1)))

    def _window(self, xs, ys, core, step):
        """Část mřížky v jádru dlaždice; krajní dlaždice i s přesahem za oblast."""
        cx0, cx1, cy0, cy1 = core
        out = []
        for a, lo, hi, end in ((xs, cx0, cx1, self.x1), (ys, cy0, cy1, self.y1)):
            i0 = int(np.searchsorted(a, lo - 1e-6))
            i1 = len(a) if hi >= end - 1e-6 else int(np.searchsorted(a, hi + 1e-6))
            out.append(slice(i0, i1))
        return tuple(out)

    def add_terrain(self, core, linear, gx0, gy0, px):
        w = self._window(self.xs, self.ys, core, self.step)
        i = np.clip((self.xs[w[0]] - gx0) / px, 0, linear.shape[0] - 1)
        j = np.clip((self.ys[w[1]] - gy0) / px, 0, linear.shape[1] - 1)
        ii, jj = np.meshgrid(i, j, indexing="ij")
        self.z[w] = map_coordinates(linear, [ii, jj], order=1, mode="nearest")

    def add_rocks(self, core, linear, gx0, gy0, px):
        """Terén po 1 m pro skály — stejné body, jaké bere _tile_rocks na serveru."""
        w = self._window(self.rock_x, self.rock_y, core, ROCK_CELL)
        i = np.clip(np.round((self.rock_x[w[0]] - gx0) / px), 0, linear.shape[0] - 1).astype(int)
        j = np.clip(np.round((self.rock_y[w[1]] - gy0) / px), 0, linear.shape[1] - 1).astype(int)
        self.rock_z[w] = linear[np.ix_(i, j)]

    def add_vegetation(self, core, height, forest, x0, y0, cell):
        w = self._window(self.veg_x, self.veg_y, core, self.veg_cell)
        i = np.clip(np.floor((self.veg_x[w[0]] - x0) / cell), 0, height.shape[0] - 1).astype(int)
        j = np.clip(np.floor((self.veg_y[w[1]] - y0) / cell), 0, height.shape[1] - 1).astype(int)
        h = height[np.ix_(i, j)]
        ok = np.isfinite(h)
        q = np.full(h.shape, VEG_NODATA, dtype=np.uint8)
        q[ok] = np.minimum(np.floor(h[ok] / VEG_Q + 1e-6), VEG_NODATA - 1)
        self.veg[w] = q
        if forest is not None:
            self.forest[w] = forest[np.ix_(i, j)]

    def add_forms(self, cands):
        if len(cands):
            self.forms.append(np.column_stack([cands[:, 0] - self.x0, cands[:, 1] - self.y0,
                                               cands[:, 2:]]))

    def _rocks(self, grid, blob):
        """Terén po 1 m jen kolem strmých míst; jinde a bez dat 0. None = skály nejsou."""
        z = self.rock_z
        gx, gy = np.gradient(z)
        with np.errstate(invalid="ignore"):
            steep = np.hypot(gx, gy) > np.tan(np.radians(SLOPE_MIN))
        if not steep.any():
            return None
        b = ROCK_BLOCK
        n = [-(-s // b) for s in z.shape]
        i, j = np.nonzero(steep)
        blocks = np.zeros(n, bool)
        blocks[i // b, j // b] = True
        blocks = binary_dilation(blocks, np.ones((3, 3), bool), iterations=-(-ROCK_MARGIN // b))
        use = np.repeat(np.repeat(blocks, b, 0), b, 1)[:z.shape[0], :z.shape[1]] & np.isfinite(z)
        base = float(np.floor(z[use].min())) - HEIGHT_Q
        q = np.where(use, np.round((np.nan_to_num(z).astype(np.float64) - base) / HEIGHT_Q), 0)
        # počítá se modulo 65536, takže stačí dva bajty na bod
        q = q.astype(np.int64).astype(np.uint16)
        d = q.copy()
        d[1:] -= q[:-1]
        r = d.copy()
        r[:, 1:] -= d[:, :-1]
        return {**grid(q, ROCK_CELL), "q": HEIGHT_Q, "base": base, "data": blob(r, "<u2")}

    def write(self, path, params, norm_scale, scale, tick_m):
        """Zapíše balíček. Vrací cestu, nebo None, když terén chybí celý."""
        valid = np.isfinite(self.z)
        if not valid.any():
            return None
        z = self.z
        if not valid.all():
            idx = distance_transform_edt(~valid, return_distances=False, return_indices=True)
            z = z[tuple(idx)]
        base = float(np.floor(z.min()))
        q = np.round((z.astype(np.float64) - base) / HEIGHT_Q).astype(np.int32)
        # rozdíl proti rovině ze tří sousedů: skoro samé malé hodnoty → dobře se balí
        d = q.copy()
        d[1:] -= q[:-1]
        r = d.copy()
        r[:, 1:] -= d[:, :-1]

        blobs, at = [], 0

        def blob(a, kind):
            nonlocal at
            a = np.ascontiguousarray(a, dtype=kind)
            raw = a.tobytes()
            if a.itemsize > 1:
                raw = np.frombuffer(raw, np.uint8).reshape(-1, a.itemsize).T.tobytes()
            data = zlib.compress(raw, 6)
            blobs.append(data)
            at += len(data)
            return {"at": at - len(data), "size": len(data), "type": kind}

        def grid(a, step):
            return {"nx": a.shape[0], "ny": a.shape[1], "step": step}

        head = {
            "v": VERSION, "x0": self.x0, "y0": self.y0,
            "width": self.x1 - self.x0, "height": self.y1 - self.y0,
            "scale": scale, "norm_scale": norm_scale, "tick_m": tick_m, "params": params,
            "terrain": {**grid(q, self.step), "q": HEIGHT_Q, "base": base,
                        "data": blob(r, "<i4"),
                        "valid": None if valid.all() else blob(valid, "|u1")},
            "rocks": self._rocks(grid, blob),
            "vegetation": None,
            "forms": blob(np.concatenate(self.forms) if self.forms else np.empty((0, 6)), "<f4"),
        }
        if (self.veg != VEG_NODATA).any():
            head["vegetation"] = {**grid(self.veg, self.veg_cell), "q": VEG_Q,
                                  "nodata": VEG_NODATA, "data": blob(self.veg, "|u1"),
                                  "forest": blob(self.forest, "|u1") if self.forest.any() else None}
        text = json.dumps(head).encode()
        with open(path, "wb") as f:
            f.write(struct.pack("<I", len(text)))
            f.write(text)
            for b in blobs:
                f.write(b)
        return path


# ---------------------------------------------------------------------------
# Mezivýsledky dlaždic pro přepočet na serveru
# ---------------------------------------------------------------------------

def _tile_path(job_dir, i):
    return os.path.join(job_dir, STORE_DIR, f"{i}.npz")


def save_tile(job_dir, i, points, core, veg, cands):
    """points: N×3 bodů terénu; veg: (height, forest | None, transform) nebo None."""
    os.makedirs(os.path.join(job_dir, STORE_DIR), exist_ok=True)
    origin = np.floor(points.min(axis=0))
    data = {"origin": origin, "points": (points - origin).astype(np.float32),
            "core": np.array(core), "cands": cands}
    if veg is not None:
        height, forest, tr = veg
        data["veg"] = np.where(np.isfinite(height), np.round(np.nan_to_num(height) * 100), -1).astype(np.int16)
        data["veg_transform"] = np.array(tuple(tr)[:6])
        if forest is not None:
            data["forest"] = np.packbits(forest)
    np.savez(_tile_path(job_dir, i), **data)


def load_tile(job_dir, i):
    """Vrací dict jako save_tile, nebo None (dlaždice bez terénu)."""
    path = _tile_path(job_dir, i)
    if not os.path.exists(path):
        return None
    from rasterio.transform import Affine
    with np.load(path) as f:
        out = {"points": f["points"].astype(np.float64) + f["origin"],
               "core": tuple(f["core"].tolist()), "cands": f["cands"], "veg": None}
        if "veg" in f:
            h = f["veg"]
            forest = None
            if "forest" in f:
                forest = np.unpackbits(f["forest"], count=h.size).reshape(h.shape).astype(bool)
            out["veg"] = (np.where(h < 0, np.nan, h / 100.0), forest, Affine(*f["veg_transform"]))
    return out


# ---------------------------------------------------------------------------
# Které vrstvy závisí na kterém nastavení
# ---------------------------------------------------------------------------

LAYER_PARAMS = {
    # největší prohlubeň rozhoduje i o tom, které jámy dostanou spádovku
    "contours": ("contour_interval", "sigma", "dep_max_diameter"),
    "rocks": ("slope_threshold",),
    "vegetation": ("bins",),
    "forms": ("dep_min_diameter", "dep_max_diameter", "dep_min_depth",
              "kno_min_diameter", "kno_max_diameter", "kno_min_height"),
}
TUNABLE = tuple(sorted({p for ps in LAYER_PARAMS.values() for p in ps}))


def changed_layers(old, new):
    return {layer for layer, names in LAYER_PARAMS.items()
            if any(old[n] != new[n] for n in names)}

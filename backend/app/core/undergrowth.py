"""
core/undergrowth.py — podrost (ISOM 407 / 409, zelené šrafy) z mračna bodů LiDAR.

Podrost je pod korunami, takže ho nejde poznat z DMR/DMP ani z fotogrammetrie
— jen z laseru, jehož část pulzů projde korunami a odrazí se od keřů.
Potřebujeme klasifikované mračno s více odrazy (třída 2 = zem):

  pl  GUGiK LiDAR (už se stahuje jako DMR) ........ lokální LAZ dlaždice
  ch  swissSURFACE3D (COPC, 2056) .................. čtení jen oblasti přes HTTP Range
  fr  IGN LiDAR HD (COPC, 2154) .................... dtto

Výpočet (buňka CELL_M × CELL_M):
  výška nad zemí h = z − průměrná výška bodů třídy 2 v buňce (díry v zemi se
  doplní z nejbližší buňky se zemí)
  n_low    = body vegetace (3–5) s LOW_MIN ≤ h < LOW_MAX  (keře, mladý porost)
  n_ground = body s h < LOW_MIN            (zem, tráva — pulz dolétl až dolů)
  n_canopy = body s h ≥ CANOPY_MIN, n_all = všechny body

  hustota podrostu  = n_low / (n_low + n_ground)   (jen z pulzů, které do pásma
                       dolétly, takže nezáleží na tom, kolik jich zachytily koruny)
  zápoj korun        = n_canopy / n_all

Výsledek = GeoTIFF UNDERGROWTH.tif (pásma: hustota, zápoj, počet pozorování)
vedle DMR; pipeline z něj na každé dlaždici udělá plochy 407/409 (jen pod
korunami — nízkou vegetaci na otevřeném prostranství už kreslí vegetace z DMP).
"""

import os
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from pyproj import CRS, Transformer

from .cancellation import DownloadCancelled

UNDERGROWTH_FILENAME = "UNDERGROWTH.tif"

CELL_M = 2.0
LOW_MIN, LOW_MAX = 0.5, 2.5
CANOPY_MIN = 3.0
# Do výpočtu nejdou: šum (7, 18), budovy (6), voda (9), mosty (17) a vyšší
# "speciální" třídy (> 18: dráty, sloupy, …)
_SKIP_CLASSES = np.array([6, 7, 9, 17, 18], dtype=np.uint8)
GROUND_CLASS = 2
# ASPRS vegetace: 3 nízká, 4 střední, 5 vysoká (swisstopo dává všechnu do 3)
_VEG_CLASSES = np.array([3, 4, 5], dtype=np.uint8)

COPC_BLOCK_M = 250.0
COPC_WORKERS = 4
COPC_HTTP_THREADS = 4


# ---------------------------------------------------------------------------
# Mřížka s počty
# ---------------------------------------------------------------------------

class UndergrowthGrid:
    """Počty bodů v buňkách CELL_M (řádek 0 = sever, jako GeoTIFF)."""

    def __init__(self, minx, miny, maxx, maxy, cell=CELL_M):
        self.cell = cell
        self.minx = np.floor(minx / cell) * cell
        self.maxy = np.ceil(maxy / cell) * cell
        self.W = int(np.ceil((maxx - self.minx) / cell))
        self.H = int(np.ceil((self.maxy - miny) / cell))
        shape = (self.H, self.W)
        self.n_low = np.zeros(shape, np.int32)
        self.n_ground = np.zeros(shape, np.int32)
        self.n_canopy = np.zeros(shape, np.int32)
        self.n_all = np.zeros(shape, np.int32)
        self._gsum = np.zeros(shape, np.float64)
        self._gcnt = np.zeros(shape, np.int32)
        self.ground = None

    def _idx(self, x, y):
        c = ((x - self.minx) / self.cell).astype(np.int64)
        r = ((self.maxy - y) / self.cell).astype(np.int64)
        ok = (c >= 0) & (c < self.W) & (r >= 0) & (r < self.H)
        return r, c, ok

    def add_ground(self, x, y, z, cls):
        m = cls == GROUND_CLASS
        r, c, ok = self._idx(x[m], y[m])
        flat = r[ok] * self.W + c[ok]
        n = self.H * self.W
        self._gsum += np.bincount(flat, weights=z[m][ok], minlength=n).reshape(self.H, self.W)
        self._gcnt += np.bincount(flat, minlength=n).reshape(self.H, self.W).astype(np.int32)

    def finalize_ground(self):
        """Průměrná výška země; buňky bez země dostanou hodnotu nejbližší buňky se zemí."""
        from scipy.ndimage import distance_transform_edt
        has = self._gcnt > 0
        if not has.any():
            self.ground = None
            return False
        g = np.where(has, self._gsum / np.maximum(self._gcnt, 1), 0.0)
        if not has.all():
            _, (ri, ci) = distance_transform_edt(~has, return_indices=True)
            g = g[ri, ci]
        self.ground = g
        return True

    def add_counts(self, x, y, z, cls):
        if self.ground is None:
            return
        keep = ~np.isin(cls, _SKIP_CLASSES) & (cls <= 18)
        r, c, ok = self._idx(x[keep], y[keep])
        r, c = r[ok], c[ok]
        h = z[keep][ok] - self.ground[r, c]
        flat = r * self.W + c
        n = self.H * self.W

        def add(arr, mask):
            arr += np.bincount(flat[mask], minlength=n).reshape(self.H, self.W).astype(np.int32)

        # Do pásma podrostu jen body klasifikované jako vegetace (3–5) — jinak
        # by se jako podrost počítaly balvany a skalky (třída 1 / neklasif.)
        veg = np.isin(cls[keep][ok], _VEG_CLASSES)
        add(self.n_all, np.ones(flat.size, bool))
        # zem = vše pod LOW_MIN + body třídy 2 vždy (na strmém svahu leží část
        # země nad průměrem buňky 2 × 2 m — nesmí z výpočtu vypadnout)
        add(self.n_ground, (h < LOW_MIN) | (cls[keep][ok] == GROUND_CLASS))
        add(self.n_low, (h >= LOW_MIN) & (h < LOW_MAX) & veg)
        add(self.n_canopy, h >= CANOPY_MIN)

    def merge_from(self, other):
        """Přičte počty z menší mřížky se stejným rastrem buněk."""
        c0 = int(round((other.minx - self.minx) / self.cell))
        r0 = int(round((self.maxy - other.maxy) / self.cell))
        rs = slice(max(r0, 0), min(r0 + other.H, self.H))
        cs = slice(max(c0, 0), min(c0 + other.W, self.W))
        ors = slice(rs.start - r0, rs.stop - r0)
        ocs = slice(cs.start - c0, cs.stop - c0)
        if rs.start >= rs.stop or cs.start >= cs.stop:
            return
        for name in ("n_low", "n_ground", "n_canopy", "n_all"):
            getattr(self, name)[rs, cs] += getattr(other, name)[ors, ocs]

    def write(self, path, epsg):
        import rasterio
        from rasterio.transform import from_origin
        obs = self.n_low + self.n_ground
        with np.errstate(invalid="ignore", divide="ignore"):
            density = np.where(obs > 0, self.n_low / obs, np.nan).astype(np.float32)
            canopy = np.where(self.n_all > 0, self.n_canopy / self.n_all, np.nan).astype(np.float32)
        profile = dict(driver="GTiff", width=self.W, height=self.H, count=3, dtype="float32",
                       crs=CRS.from_epsg(epsg).to_wkt(), nodata=np.nan, compress="deflate",
                       transform=from_origin(self.minx, self.maxy, self.cell, self.cell))
        with rasterio.open(path, "w", **profile) as dst:
            dst.write(density, 1)
            dst.write(canopy, 2)
            dst.write(obs.astype(np.float32), 3)
            dst.set_band_description(1, "undergrowth_density")
            dst.set_band_description(2, "canopy_fraction")
            dst.set_band_description(3, "observations")
        return path


# ---------------------------------------------------------------------------
# Lokální LAZ soubory (Polsko)
# ---------------------------------------------------------------------------

def _horizontal(crs):
    if crs is not None and crs.is_compound:
        for sub in crs.sub_crs_list:
            if sub.is_projected or sub.is_geographic:
                return sub
    return crs


def _overlap(x0, y0, x1, y1, tr, clip):
    """Plocha průniku obdélníku (případně převedeného do cílového CRS) s clip."""
    if tr:
        xs, ys = tr.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    w = min(x1, clip[2]) - max(x0, clip[0])
    h = min(y1, clip[3]) - max(y0, clip[1])
    return max(w, 0) * max(h, 0)


def from_laz_files(paths, out_tif, target_epsg, clip, default_epsg=None,
                   progress_cb=None, cancel_check=None):
    """Dva průchody přes soubory: 1) výška země, 2) počty. clip v target_epsg."""
    import laspy
    minx, miny, maxx, maxy = clip
    grid = UndergrowthGrid(minx, miny, maxx, maxy)
    target = CRS.from_epsg(target_epsg)

    def iterate():
        for path in paths:
            with laspy.open(path) as fh:
                try:
                    src = _horizontal(fh.header.parse_crs())
                except Exception:
                    src = None
                if src is None:
                    src = CRS.from_epsg(default_epsg or target_epsg)
                tr = None if src.equals(target) else Transformer.from_crs(src, target, always_xy=True)
                # GUGiK má prohozené osy (x = sever). Rozhoduje rozsah CELÉ dlaždice
                # z hlavičky — prvních pár tisíc bodů může ležet mimo oblast.
                h = fh.header
                swap = _overlap(h.y_min, h.x_min, h.y_max, h.x_max, tr, clip) > \
                    _overlap(h.x_min, h.y_min, h.x_max, h.y_max, tr, clip)
                for ch in fh.chunk_iterator(2_000_000):
                    if cancel_check and cancel_check():
                        raise DownloadCancelled()
                    x = np.asarray(ch.x, np.float64)
                    y = np.asarray(ch.y, np.float64)
                    if swap:
                        x, y = y, x
                    if tr:
                        x, y = tr.transform(x, y)
                    m = (x >= minx) & (x <= maxx) & (y >= miny) & (y <= maxy)
                    if m.any():
                        yield (x[m], y[m], np.asarray(ch.z, np.float64)[m],
                               np.asarray(ch.classification, np.uint8)[m])

    t0 = time.time()
    for pts in iterate():
        grid.add_ground(*pts)
    if not grid.finalize_ground():
        if progress_cb:
            progress_cb("Podrost: v mračnu nejsou body země — přeskakuji")
        return None
    for pts in iterate():
        grid.add_counts(*pts)
    grid.write(out_tif, target_epsg)
    if progress_cb:
        progress_cb(f"Podrost spočten ({time.time() - t0:.0f} s)")
    return out_tif


# ---------------------------------------------------------------------------
# COPC přes HTTP (Švýcarsko, Francie) — po blocích, ať se nedrží v paměti
# desítky milionů bodů najednou
# ---------------------------------------------------------------------------

def _copc_block(url, src_epsg, target_epsg, bx0, by0, bx1, by1, clip):
    """Body jednoho bloku (v src CRS) → malá mřížka v target CRS."""
    import laspy
    with laspy.CopcReader.open(url, http_num_threads=COPC_HTTP_THREADS) as r:
        p = r.query(laspy.copc.Bounds(mins=np.array([bx0, by0]), maxs=np.array([bx1, by1])))
    if len(p) == 0:
        return None
    x = np.asarray(p.x, np.float64)
    y = np.asarray(p.y, np.float64)
    z = np.asarray(p.z, np.float64)
    c = np.asarray(p.classification, np.uint8)
    del p
    if src_epsg != target_epsg:
        x, y = Transformer.from_crs(src_epsg, target_epsg, always_xy=True).transform(x, y)
    minx, miny, maxx, maxy = clip
    m = (x >= minx) & (x <= maxx) & (y >= miny) & (y <= maxy)
    if not m.any():
        return None
    x, y, z, c = x[m], y[m], z[m], c[m]
    g = UndergrowthGrid(x.min(), y.min(), x.max(), y.max())
    g.add_ground(x, y, z, c)
    if not g.finalize_ground():
        return None
    g.add_counts(x, y, z, c)
    return g


def from_copc(tiles, out_tif, target_epsg, clip, progress_cb=None, cancel_check=None):
    """
    tiles: [(url, src_epsg, (tminx, tminy, tmaxx, tmaxy) v src_epsg)]
    clip:  (minx, miny, maxx, maxy) v target_epsg
    """
    minx, miny, maxx, maxy = clip
    grid = UndergrowthGrid(minx, miny, maxx, maxy)
    # Oblast v CRS každé dlaždice (průnik s dlaždicí) → bloky
    jobs = []
    for url, src_epsg, tb in tiles:
        if src_epsg != target_epsg:
            tr = Transformer.from_crs(target_epsg, src_epsg, always_xy=True)
            xs, ys = tr.transform([minx, maxx, minx, maxx], [miny, miny, maxy, maxy])
            a0, b0, a1, b1 = min(xs), min(ys), max(xs), max(ys)
        else:
            a0, b0, a1, b1 = clip
        a0, b0 = max(a0, tb[0]), max(b0, tb[1])
        a1, b1 = min(a1, tb[2]), min(b1, tb[3])
        if a0 >= a1 or b0 >= b1:
            continue
        # bloky zarovnané na buňky, ať se mřížky bloků skládají beze švů
        xa = np.arange(np.floor(a0 / CELL_M) * CELL_M, a1, COPC_BLOCK_M)
        ya = np.arange(np.floor(b0 / CELL_M) * CELL_M, b1, COPC_BLOCK_M)
        for bx in xa:
            for by in ya:
                jobs.append((url, src_epsg, bx, by, min(bx + COPC_BLOCK_M, a1), min(by + COPC_BLOCK_M, b1)))
    if not jobs:
        return None

    t0 = time.time()
    done = [0]
    with ThreadPoolExecutor(max_workers=COPC_WORKERS) as ex:
        futs = [ex.submit(_copc_block, u, se, target_epsg, a, b, c, d, clip) for u, se, a, b, c, d in jobs]
        for f in futs:
            if cancel_check and cancel_check():
                ex.shutdown(wait=False, cancel_futures=True)
                raise DownloadCancelled()
            try:
                g = f.result()
            except Exception as e:
                print(f"[undergrowth] blok selhal: {e}")
                g = None
            if g is not None:
                grid.merge_from(g)
            done[0] += 1
            if progress_cb:
                progress_cb(f"Podrost: mračno bodů {done[0]}/{len(jobs)} bloků")
    if grid.n_all.sum() == 0:
        return None
    grid.write(out_tif, target_epsg)
    if progress_cb:
        progress_cb(f"Podrost spočten ({time.time() - t0:.0f} s)")
    return out_tif


# ---------------------------------------------------------------------------
# Katalogy dlaždic
# ---------------------------------------------------------------------------

def _get_json(url, params):
    import requests
    from .raster_sources import USER_AGENT
    r = requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=120)
    r.raise_for_status()
    return r.json()


def tiles_ch(bbox):
    """swissSURFACE3D: nejnovější COPC pro každou 1km dlaždici (starší .las.zip se přeskočí)."""
    js = _get_json("https://data.geo.admin.ch/api/stac/v1/collections/ch.swisstopo.swisssurface3d/items",
                   {"bbox": f"{bbox['min_lon']},{bbox['min_lat']},{bbox['max_lon']},{bbox['max_lat']}",
                    "limit": 100})
    best = {}
    for f in js.get("features", []):
        # id: swisssurface3d_<rok>_<E>-<N> (km)
        _, year, tile = f["id"].rsplit("_", 2)
        for a in f["assets"].values():
            if a["href"].endswith(".copc.laz") and (tile not in best or year > best[tile][0]):
                best[tile] = (year, a["href"])
    out = []
    for tile, (_, href) in best.items():
        e, n = (int(v) * 1000 for v in tile.split("-"))
        out.append((href, 2056, (e, n, e + 1000, n + 1000)))
    return out


def tiles_fr(bbox):
    """IGN LiDAR HD: klasifikované COPC dlaždice 1 km (Lambert-93) z WFS katalogu."""
    js = _get_json("https://data.geopf.fr/wfs/ows", {
        "SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature",
        "TYPENAME": "IGNF_LIDAR-HD_METADONNEE:metadata", "outputFormat": "application/json",
        "SRSName": "EPSG:4326", "count": 200,
        # WFS 2.0 + EPSG:4326 = pořadí lat,lon
        "BBOX": f"{bbox['min_lat']},{bbox['min_lon']},{bbox['max_lat']},{bbox['max_lon']}",
    })
    out = []
    for f in js.get("features", []):
        p = f.get("properties") or {}
        url = p.get("url_npl") or ""
        if not url.startswith("https://data.geopf.fr/") or not url.endswith(".copc.laz"):
            continue
        # coordonnees_nw "0673-6812" = levý horní roh v km
        x_km, y_km = (int(v) for v in p["coordonnees_nw"].split("-"))
        out.append((url, 2154, (x_km * 1000, (y_km - 1) * 1000, (x_km + 1) * 1000, y_km * 1000)))
    return out


COPC_SOURCES = {"ch": tiles_ch, "fr": tiles_fr}


def build_for_bbox(source_keys, bbox, out_tif, target_epsg, clip, progress_cb=None, cancel_check=None):
    """Podrost z COPC zdrojů (ch/fr), které bbox pokrývají. Chyba = mapa bez podrostu."""
    tiles = []
    for k in source_keys:
        fn = COPC_SOURCES.get(k)
        if not fn:
            continue
        try:
            t = fn(bbox)
            if progress_cb:
                progress_cb(f"Podrost ({k}): {len(t)} dlaždic mračna bodů")
            tiles += t
        except Exception as e:
            if progress_cb:
                progress_cb(f"Podrost ({k}): katalog dlaždic selhal ({e})")
    if not tiles:
        return None
    return from_copc(tiles, out_tif, target_epsg, clip, progress_cb, cancel_check)


# ---------------------------------------------------------------------------
# Raster → plochy 407 / 409 (volá pipeline pro každou dlaždici)
# ---------------------------------------------------------------------------

# Prahy hustoty podrostu (podíl pulzů z pásma 0,5–2,5 m, které tam něco zastavilo)
SLOW_MIN = 0.30      # 407 pomalý běh, dobrá viditelnost
WALK_MIN = 0.55      # 409 chůze, dobrá viditelnost
CANOPY_REQ = 0.25    # podrost jen pod korunami
MIN_OBS = 12         # min. počet pozorování v okně 3×3 buňky (6 × 6 m)
MIN_AREA_MM2 = 4.0   # menší plochy se zahodí (mm² na mapě)


def undergrowth_polygons(tif_path, bounds, scale=10_000):
    """
    Vrátí [(geometry, 'Podrost_pomaly'|'Podrost_chuze')] pro oblast bounds
    (minx, miny, maxx, maxy) v CRS rasteru.
    """
    import rasterio
    from rasterio.windows import from_bounds
    from rasterio.features import shapes
    from scipy.ndimage import uniform_filter, binary_opening, binary_closing
    from shapely.geometry import shape

    with rasterio.open(tif_path) as src:
        win = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
        win = win.intersection(rasterio.windows.Window(0, 0, src.width, src.height))
        if win.width < 3 or win.height < 3:
            return []
        dens, canopy, obs = src.read([1, 2, 3], window=win)
        transform = src.window_transform(win)
        cell = src.res[0]

    obs = np.nan_to_num(obs)
    low = np.nan_to_num(dens) * obs
    # Vyhlazení přes okno 3×3: poměr ze součtů (ne průměr poměrů)
    low_s = uniform_filter(low, 3, mode="nearest")
    obs_s = uniform_filter(obs, 3, mode="nearest")
    can_s = uniform_filter(np.nan_to_num(canopy), 3, mode="nearest")
    with np.errstate(invalid="ignore", divide="ignore"):
        d = np.where(obs_s * 9 >= MIN_OBS, low_s / obs_s, 0.0)
    under = can_s >= CANOPY_REQ

    cls = np.zeros(d.shape, np.uint8)
    cls[(d >= SLOW_MIN) & under] = 1
    cls[(d >= WALK_MIN) & under] = 2
    # úklid šumu: zavřít malé díry, otevřít osamělé buňky
    out = np.zeros_like(cls)
    for v in (1, 2):
        m = cls >= v
        m = binary_closing(m, iterations=1)
        m = binary_opening(m, iterations=1)
        out[m] = v

    min_area = MIN_AREA_MM2 * (scale / 1000) ** 2
    res = []
    for geom, v in shapes(out, mask=out > 0, transform=transform):
        g = shape(geom)
        if g.area < min_area:
            continue
        g = g.simplify(cell * 0.75).buffer(cell * 0.5).buffer(-cell * 0.5)
        if not g.is_empty:
            res.append((g, "Podrost_chuze" if v == 2 else "Podrost_pomaly"))
    return res

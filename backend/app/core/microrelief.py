"""
core/microrelief.py — malé tvary reliéfu: kupky (109), prohlubně (111),
jámy (112) a erozní rýhy (107/108) z vyhlazeného DMR.

Dřív se kupky a prohlubně hledaly zaplavením terénu (výška nad úrovní přelivu).
To najde jen tvar s vlastním uzavřeným vrcholem — metrová kupka ve svahu 15°
ho ale nemá a ztratila se. Tady rozhoduje zakřivení plochy, na které sklon svahu
nemá vliv: kupka je vypouklá do všech směrů, jáma vydutá do všech směrů, rýha
jen napříč. Zakřivení ve více měřítkách se převádí na výšku tvaru v metrech.
"""
import numpy as np
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates, maximum_filter

GRID_M = 1.0                    # pracovní mřížka; jemnější detail data nemají
FORM_SCALES_M = (1.0, 1.5, 2.2, 3.2, 4.2)
GULLY_SCALES_M = (1.5, 2.2, 3.2)
TREND_M = 40.0                  # odečtený hrubý tvar terénu (jen kvůli přesnosti)
ROUNDNESS = 0.45                # poměr zakřivení ve dvou směrech; méně = hřbítek, ne kupka
RING_FACTOR = 1.4               # poloměr okolí, proti kterému se měří výška (× průměr tvaru)
RING_MAX_WAVE = 0.15            # zvlnění okolí ku výšce tvaru; víc = hrana svahu nebo břeh
FORM_MAX_SLOPE_DEG = 25.0       # na strmějším svahu jsou „kupky“ jen nerovnosti svahu
PIT_SIDE_DEG = 25.0             # strmější stěny → jáma (112), jinak prohlubeň (111)
GULLY_MIN_DEPTH_M = 1.0         # ISOM 107
GULLY_MIN_LENGTH_M = 30.0
EDGE_M = 12.0                   # pás u okraje dat, kde zakřivení nejde spočítat
MIN_FORM_HEIGHT_M = 0.1         # nejnižší výška, kterou jde v aplikaci nastavit


def coarse_grid(dem, pixel_size):
    """DEM průměrovaný na ~GRID_M bez trendu. Vrací (z, valid, krok)."""
    k = max(1, int(round(GRID_M / pixel_size)))
    nx, ny = dem.shape[0] // k, dem.shape[1] // k
    z = dem[:nx * k, :ny * k].reshape(nx, k, ny, k).mean(axis=(1, 3))
    valid = np.isfinite(z)
    w = gaussian_filter(valid.astype(float), TREND_M / (k * pixel_size))
    base = float(np.nanmean(z)) if valid.any() else 0.0
    f = np.where(valid, z - base, 0.0)
    trend = gaussian_filter(f, TREND_M / (k * pixel_size)) / np.maximum(w, 1e-6)
    return np.where(valid, f - trend, 0.0), valid, k * pixel_size


def _curvature(z, sigma_px):
    """Hlavní zakřivení × sigma² (metry): menší, větší a složky pro směr."""
    def d(order):
        return gaussian_filter(z, sigma_px, order=order, truncate=5.0) * sigma_px ** 2
    xx, xy, yy = d((2, 0)), d((1, 1)), d((0, 2))
    mean, rad = (xx + yy) / 2, np.hypot((xx - yy) / 2, xy)
    return mean - rad, mean + rad, xx, xy, yy


def _safe(valid, step):
    return distance_transform_edt(np.pad(valid, 1))[1:-1, 1:-1] * step > EDGE_M


_RING = np.linspace(0, 2 * np.pi, 24, endpoint=False)


def _above_surroundings(z, i, j, radius_px):
    """Výška bodů (pole i, j, radius_px) nad šikmou rovinou proloženou prstencem
    kolem každého z nich, zvlnění prstence proti té rovině (m) a její sklon na
    jeden krok mřížky."""
    c, s = np.cos(_RING), np.sin(_RING)
    r = radius_px[:, None]
    v = np.mean([map_coordinates(z, [i[:, None] + q * r * c, j[:, None] + q * r * s],
                                 order=1, mode="nearest") for q in (0.9, 1.0, 1.1)], axis=0)
    a, b, mid = 2 * np.mean(v * c, axis=1), 2 * np.mean(v * s, axis=1), v.mean(axis=1)
    wave = np.sqrt(np.mean((v - (a[:, None] * c + b[:, None] * s + mid[:, None])) ** 2, axis=1))
    return z[i, j] - mid, wave, np.hypot(a, b) / radius_px


def small_form_candidates(z, valid, step, sign):
    """
    Všechny možné kupky (sign=+1) / prohlubně (sign=-1) jako pole řádků
    [i, j, výška m, průměr m, síla m] v souřadnicích mřížky. Na nastavení
    aplikace nezávisí — to z nich jen vybírá (select_forms), takže výběr jde
    měnit bez nového výpočtu. Měřítko, ve kterém je zakřivení nejsilnější, dává
    průměr; výška se měří proti rovině okolí, takže nezáleží na sklonu svahu.

    Změřená výška je menší než skutečná (vyhlazení, řídké body): metrová kupka
    vyjde z DMR 5G zhruba na 0,5 m.
    """
    best = np.zeros(z.shape)
    size = np.zeros(z.shape)
    for s in FORM_SCALES_M:
        lo, hi, *_ = _curvature(-sign * z, s / step)
        ok = (lo > 0) & (lo >= ROUNDNESS * hi)
        h = np.where(ok, 4.0 * np.sqrt(np.maximum(lo, 0) * np.maximum(hi, 0)), 0.0)
        up = h > best
        best[up], size[up] = h[up], 2.355 * s      # průměr v polovině výšky
    rad = int(round(6.0 / step))
    peak = (best >= 0.8 * MIN_FORM_HEIGHT_M) & (best == maximum_filter(best, 2 * rad + 1)) \
        & _safe(valid, step)
    i, j = np.nonzero(peak)
    if not len(i):
        return np.empty((0, 5))
    d = size[i, j]
    h, wave, grad = _above_surroundings(z, i, j, RING_FACTOR * d / step)
    h = h * sign
    ok = (h >= MIN_FORM_HEIGHT_M) & (wave <= RING_MAX_WAVE * h) \
        & (grad <= np.tan(np.radians(FORM_MAX_SLOPE_DEG)) * step)
    return np.column_stack([i, j, h, d, best[i, j]])[ok]


def select_forms(cands, knoll, depression):
    """
    Z kandidátů (řádky x, y, výška, průměr, síla, sign) vybere tvary podle
    nastavení (min. výška, min. průměr, max. průměr). Stejná pravidla má
    frontend/src/tuning/forms.js. Vrací dict: knolls, depressions, pits (Point).
    """
    from shapely.geometry import Point
    out = {"knolls": [], "depressions": [], "pits": []}
    for x, y, h, d, strength, sign in cands:
        h_min, d_min, d_max = knoll if sign > 0 else depression
        if not (d_min <= d <= d_max * 1.05 and h >= h_min and strength >= 0.8 * h_min):
            continue
        key = "knolls" if sign > 0 else "pits" if has_steep_sides(h, d) else "depressions"
        out[key].append(Point(x, y))
    return out


def has_steep_sides(height, diameter):
    """Největší sklon stěny tvaru dané výšky a průměru (v polovině výšky)."""
    return np.degrees(np.arctan(0.607 * height / (diameter / 2.355))) >= PIT_SIDE_DEG


def gully_lines(z, valid, step, slope_grid, min_depth=GULLY_MIN_DEPTH_M,
                min_length=GULLY_MIN_LENGTH_M, min_slope_deg=4.0):
    """
    Osy rýh jako pole vrcholů [(N×2 souřadnic mřížky, medián hloubky), ...].
    Rýha = vydutá napříč, rovná podél a mířící zhruba po spádu (cesta nebo hrana
    pole vedená po vrstevnici projde stejným zakřivením, ale ne směrem).
    """
    from skimage.morphology import skeletonize
    from skimage.measure import label
    depth = np.zeros(z.shape)
    along = np.zeros(z.shape + (2,))
    for s in GULLY_SCALES_M:
        lo, hi, xx, xy, yy = _curvature(z, s / step)
        h = np.where((hi > 0) & (np.abs(lo) < 0.5 * hi), 2.6 * hi, 0.0)
        up = h > depth
        ang = 0.5 * np.arctan2(2 * xy, xx - yy)     # směr největšího zakřivení (napříč)
        depth[up] = h[up]
        along[up, 0], along[up, 1] = -np.sin(ang[up]), np.cos(ang[up])
    gx, gy = slope_grid
    g = np.hypot(gx, gy)
    downhill = np.abs(along[..., 0] * gx + along[..., 1] * gy) / np.maximum(g, 1e-9)
    good = _safe(valid, step) & (downhill > 0.7) & (g > np.tan(np.radians(min_slope_deg)))
    weak, strong = good & (depth >= 0.6 * min_depth), good & (depth >= min_depth)
    lab = label(weak, connectivity=2)
    keep = np.unique(lab[strong])
    skel = skeletonize(np.isin(lab, keep[keep > 0]))
    out = []
    for path in _skeleton_paths(skel):
        length = np.hypot(*np.diff(path, axis=0).T).sum() * step
        d = np.median(map_coordinates(depth, path.T.astype(float), order=1))
        if length >= min_length and d >= min_depth:
            out.append((path, float(d)))
    return out


def _skeleton_paths(skel):
    """Rozdělí kostru na větve; z každé komponenty bere postupně nejdelší cesty."""
    import networkx as nx
    ii, jj = np.nonzero(skel)
    G = nx.Graph()
    pts = set(zip(ii.tolist(), jj.tolist()))
    for a, b in pts:
        for da, db in ((0, 1), (1, 0), (1, 1), (1, -1)):
            q = (a + da, b + db)
            if q in pts:
                G.add_edge((a, b), q, weight=float(np.hypot(da, db)))
    for comp in list(nx.connected_components(G)):
        H = G.subgraph(comp).copy()
        while H.number_of_edges() > 0:
            parts = max(nx.connected_components(H), key=len)
            S = H.subgraph(parts)
            a = next(iter(parts))
            d = nx.single_source_dijkstra_path_length(S, a)
            u = max(d, key=d.get)
            dist, paths = nx.single_source_dijkstra(S, u)
            path = paths[max(dist, key=dist.get)]
            if len(path) < 8:
                break
            yield np.array(path)
            H.remove_nodes_from(path)


def detect(dem, x0, y0, pixel_size, avoid=None):
    """
    Malé tvary jedné dlaždice nezávisle na nastavení aplikace.

    dem          osy (x, y), NaN = bez dat; x0, y0 = souřadnice prvního vzorku
    avoid        plocha kolem cest, vody a budov — násep nebo výkop není kupka
    Vrací (kandidáti, rýhy): pole N×6 pro select_forms a seznam LineString.
    """
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    from shapely.prepared import prep

    if not np.isfinite(dem).any():
        return np.empty((0, 6)), []
    z, valid, step = coarse_grid(dem, pixel_size)
    off = (step - pixel_size) / 2                  # střed buňky hrubší mřížky
    near = prep(avoid) if avoid is not None and not avoid.is_empty else None

    def xy(i, j):
        return x0 + off + i * step, y0 + off + j * step

    cands = []
    for sign in (1, -1):
        c = small_form_candidates(z, valid, step, sign)
        x, y = xy(c[:, 0], c[:, 1])
        cands.append(np.column_stack([x, y, c[:, 2:], np.full(len(c), sign)]))
    cands = np.concatenate(cands)
    if near is not None:
        cands = cands[[not near.intersects(Point(p)) for p in cands[:, :2]]]
    gullies = []

    # sklon z původního terénu: v z chybí odečtený trend
    k = int(round(step / pixel_size))
    coarse = dem[:z.shape[0] * k:k, :z.shape[1] * k:k]
    coarse = np.where(np.isfinite(coarse), coarse, np.nanmean(coarse))
    slope = np.gradient(gaussian_filter(coarse, 6.0 / step), step)
    for path, _depth in gully_lines(z, valid, step, slope):
        # kostra jde po pixelech → vyhladit a zjednodušit
        pts = np.column_stack(xy(path[:, 0], path[:, 1])).astype(float)
        smooth = pts.copy()
        for _ in range(3):
            smooth[1:-1] = (smooth[:-2] + 2 * smooth[1:-1] + smooth[2:]) / 4
        line = LineString(smooth).simplify(0.5)
        if avoid is not None and line.intersection(avoid).length > 0.4 * line.length:
            continue
        gullies.append(line)
    if gullies:
        # nejhlubší místo rýhy není samostatná prohlubeň
        in_gully = prep(unary_union(gullies).buffer(8.0))
        cands = cands[[s > 0 or not in_gully.intersects(Point(x, y))
                       for x, y, _h, _d, _b, s in cands]]
    return cands.reshape(-1, 6), gullies

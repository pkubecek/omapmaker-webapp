"""
core/rocks.py — skály z terénu podle skutečného tvaru.

  věž, skalní blok (206)   strmé stěny kolem dokola → vyplněný půdorys;
                           ve skalním městě i bloky přirostlé ke svahu a stěny
  sráz (201, nízký 202)    holá stěna (lom, hrana plošiny) → linie po horní
                           hraně, spád vpravo ve směru kreslení

Mezi bloky zůstávají průchody: úzká hluboká ulička se nakreslí aspoň 0,3 mm
široká (nejmenší mezera podle klíče), i když je ve skutečnosti užší.

Stejný výpočet je v prohlížeči pro ladění (frontend/src/tuning/rocks.js) —
měnit se musí obojí. Proto jen jednoduché operace na mřížce 1 m, bez knihoven,
které v JavaScriptu nejsou.
"""
import geopandas as gpd
import numpy as np
from scipy import ndimage as ndi
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Polygon

CELL = 1.0               # m
MARGIN = 80              # buněk; tak daleko od strmého místa výpočet sahá

TOWER_MIN_H = 3.0        # m nad okolním dnem
SLOT_MIN_H = 2.0         # m; hloubka uličky mezi bloky
GAP_MM = 0.3             # nejužší kreslená mezera
WALL_TOL_DEG = 9.0       # stěna = o tolik mírnější než práh
LEAK_CELLS = 6           # tolik buněk mírného terénu na okraji → není to věž, ale kopec
LEAK_SHARE = 0.35        # totéž pro blok přirostlý ke svahu: podíl obvodu plošky
RING_LOWER = 0.8         # podíl okolí, které musí být níž
RING_WALL = 0.6          # podíl obvodu, který musí být strmý
CITY_R = 24              # buněk; skalní město = aspoň CITY_SHARE plochy v okolí jsou věže
CITY_SHARE = 0.08
LOOSE_SHARE = 0.15       # nebo aspoň tolik přirostlých bloků a stěny na různé strany
ONE_SIDE = 0.55          # shoda směru stěn v okolí; lomová stěna má kolem 0,9
TOP_MAX = 900            # buněk; největší ploška mezi stěnami, která se vyplní
YARD_CELLS = 40          # nejmenší volný dvorek uvnitř bloku
CITY_LOWER = 0.55        # ve skalním městě stačí blok volný jen z větší části
CITY_WALL = 0.5
COHERENCE = 0.75         # shoda směru spádu; v úzkých zářezech je malá

CLIFF_MIN_MM = 0.6       # nejkratší sráz podle klíče
CLIFF_MIN_H = 1.0        # m; nižší se nekreslí
SPUR_MM = 0.45
SEARCH = 12.0            # m; jak daleko se hledá hrana a pata srázu

CROSS = ndi.generate_binary_structure(2, 1)
EIGHT = np.ones((3, 3), bool)


def is_sprint(scale) -> bool:
    return scale <= 5_000


def _mm(scale) -> float:
    """Metrů na milimetr mapy (ISOM se kreslí pro 1:15 000 a zvětšuje)."""
    return scale / 1000 if is_sprint(scale) else 15.0


def _octagon(z, square, cross, op):
    """Eroze (np.minimum) nebo dilatace (np.maximum) osmiúhelníkem."""
    f = ndi.minimum_filter if op is np.minimum else ndi.maximum_filter
    z = f(z, size=2 * square + 1, mode="nearest")
    for _ in range(cross):
        z = f(z, footprint=CROSS, mode="nearest")
    return z


def _drop_small(mask, cells, structure=CROSS):
    """Bez souvislých skupin do `cells` buněk včetně."""
    lab, n = ndi.label(mask, structure)
    if not n:
        return mask
    ok = np.bincount(lab.ravel()) > cells
    ok[0] = False
    return ok[lab]


def _skeleton(mask):
    """Kostra masky (Zhang, Suen 1984). Ne skimage: to maže podle jiných pravidel
    než výpočet v prohlížeči a věže pak vycházely jinak."""
    n, m = mask.shape
    o = np.zeros((n + 2) * (m + 2), np.uint8)
    o.reshape(n + 2, m + 2)[2:n, 2:m] = mask[1:-1, 1:-1]
    w = m + 2
    ring = np.array([-w, -w + 1, 1, w + 1, w, w - 1, -1, -w - 1])     # p2 … p9
    cells = np.flatnonzero(o)
    changed = True
    while changed and len(cells):
        changed = False
        for last in (0, 1):
            p = o[cells[:, None] + ring]
            b = p.sum(axis=1)
            a = ((p == 0) & (np.roll(p, -1, axis=1) == 1)).sum(axis=1)
            n_, e_, s_, w_ = (p[:, k] for k in (0, 2, 4, 6))
            block = (n_ & e_ & w_) | (n_ & s_ & w_) if last else (n_ & e_ & s_) | (e_ & s_ & w_)
            gone = (b >= 2) & (b <= 6) & (a == 1) & (block == 0)
            if gone.any():
                changed = True
                o[cells[gone]] = 0
                cells = cells[~gone]
    return o.reshape(n + 2, m + 2)[1:-1, 1:-1].astype(bool)


def _towers(z, grad, steep, slope, thr, mm):
    top = z - _octagon(_octagon(z, 12, 8, np.minimum), 12, 8, np.maximum)
    if not (top > TOWER_MIN_H).any():
        return np.zeros(z.shape, bool), np.zeros(z.shape, bool)
    slot = _octagon(_octagon(z, 2, 2, np.maximum), 2, 2, np.minimum) - z > SLOT_MIN_H
    middle = _skeleton(_drop_small(slot, 8, EIGHT))
    r = GAP_MM * mm / 2 + 0.5
    k = np.arange(-int(r), int(r) + 1)
    passage = slot | ndi.binary_dilation(middle, k[:, None] ** 2 + k[None] ** 2 <= r * r)

    m = ndi.binary_fill_holes(ndi.binary_opening((top > TOWER_MIN_H) & ~passage, CROSS))
    wall = ndi.binary_dilation(slope > thr - WALL_TOL_DEG, CROSS)
    near_steep = ndi.binary_dilation(steep, CROSS, iterations=2)
    towers = _blocks(z, m, passage, wall, near_steep, mm, 0.0, RING_LOWER, RING_WALL)
    loose = _blocks(z, m, passage, wall, near_steep, mm, LEAK_SHARE, CITY_LOWER, CITY_WALL)
    yard = _drop_small(top < 1.0, YARD_CELLS)            # dvorek uvnitř bloku leží na dně
    towers &= ~yard
    loose &= ~yard
    # skalní město: věže, nebo žebra a bloky se stěnami na všechny strany; lomová
    # stěna spadá v celém okolí na jednu
    box = lambda a: ndi.uniform_filter(a.astype(float), 2 * CITY_R + 1, mode="constant")
    gx, gy = grad
    one_side = np.hypot(box(gx * steep), box(gy * steep)) / (box(np.hypot(gx, gy) * steep) + 1e-6)
    city = (box(towers) > CITY_SHARE) | ((box(loose) > LOOSE_SHARE) & (one_side < ONE_SIDE))
    if not city.any():
        return towers, city
    # tam je i blok přirostlý ke svahu a samotná stěna skála, ne sráz
    towers |= city & loose & ~passage
    free = passage & ~towers
    walls = steep & city & ~free & ~towers               # pata věže k ní už nepatří
    far = _drop_small(walls & ~ndi.binary_dilation(towers, CROSS, iterations=3), 12)
    walls &= ndi.binary_dilation(far, CROSS, iterations=3)
    rock = ndi.binary_closing(towers | walls, CROSS) & ~free
    rock = ndi.binary_opening(rock, CROSS) | towers
    # plošky obklopené stěnami; dolík mezi nimi zůstane volný
    lab, n = ndi.label(ndi.binary_fill_holes(rock) & ~rock & ~passage, CROSS)
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        sl = tuple(slice(max(s.start - 3, 0), s.stop + 3) for s in sl)
        hole = lab[sl] == i
        ring = ndi.binary_dilation(hole, CROSS, iterations=2) & rock[sl]
        if hole.sum() <= TOP_MAX and ring.any() and z[sl][hole].mean() > z[sl][ring].mean():
            rock[sl] |= hole
    # díry menší, než co jde na mapě nakreslit
    rock = ~_drop_small(~rock, (GAP_MM * mm) ** 2)
    rock = _drop_small(rock, 0.6 * (0.4 * mm) ** 2)
    return rock, city


def _blocks(z, m, passage, wall, near_steep, mm, leak_share, lower, walls):
    """Bloky z vyvýšených míst `m`, které mají dost volného okolí a stěn."""
    # mírný terén, který do tvaru vbíhá zvenku (kopec, plošina), k věži nepatří
    flat = m & ~wall
    lab, n = ndi.label(flat, CROSS)
    rim = m & ndi.binary_dilation(~(m | passage), CROSS, iterations=2)
    leak = np.bincount(lab[rim], minlength=n + 1)
    edge = flat & ~ndi.binary_erosion(flat, CROSS, iterations=2)
    open_side = (leak > LEAK_CELLS) & (leak > leak_share * np.bincount(lab[edge], minlength=n + 1))
    open_side[0] = False
    m = m & ~ndi.binary_opening(open_side[lab], CROSS)
    m = ndi.binary_fill_holes(ndi.binary_opening(m, CROSS))

    lab, n = ndi.label(m, CROSS)
    keep = np.zeros(n + 1, bool)
    min_cells = 0.6 * (0.4 * mm) ** 2
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        sl = tuple(slice(max(s.start - 4, 0), s.stop + 4) for s in sl)
        part = lab[sl] == i
        if part.sum() < min_cells:
            continue
        grown = ndi.binary_dilation(part, CROSS)
        ring = ndi.binary_dilation(grown, CROSS, iterations=2) & ~grown
        if not ring.any():
            continue
        level = np.percentile(z[sl][part], 75) - 0.8 * TOWER_MIN_H
        edge = part & ~ndi.binary_erosion(part, CROSS)
        # ulička je nakreslená širší než ve skutečnosti, její okraj už může být nahoře
        keep[i] = (((z[sl] < level) | passage[sl])[ring].mean() >= lower
                   and near_steep[sl][edge].mean() >= walls)
    return keep[lab]


def _tower_polygons(mask, mm):
    from skimage.measure import find_contours
    if not mask.any():
        return []
    f = np.pad(ndi.gaussian_filter(mask.astype(float), 0.9), 1)
    outer, holes = [], []
    for c in find_contours(f, 0.5):
        if len(c) < 4:
            continue
        x, y = c.T
        turn = np.dot(x[:-1], y[1:]) - np.dot(x[1:], y[:-1])      # díra se obchází opačně
        p = Polygon(c - 1).buffer(0).simplify(0.25)
        if not p.is_empty:
            (outer if turn < 0 else holes).append(p)
    out = []
    for p in outer:
        if p.area >= 0.5 * (0.4 * mm) ** 2:
            for h in holes:
                if p.intersects(h):
                    p = p.difference(h)
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# Srázy: kostra strmého pásu → čáry
# ---------------------------------------------------------------------------

_N8 = [(-1, 0), (0, -1), (0, 1), (1, 0), (-1, -1), (-1, 1), (1, -1), (1, 1)]


class _Skeleton:
    """Kostra jako graf: úseky mezi konci a křižovatkami."""

    def __init__(self, mask):
        self.pts = set(map(tuple, np.argwhere(_skeleton(mask)).tolist()))

    def near(self, p):
        i, j = p
        out = []
        for a, b in _N8:
            q = (i + a, j + b)
            # úhlopříčka jen tam, kde se nedá projít přes hranu
            if q in self.pts and not (a and b and ((i + a, j) in self.pts or (i, j + b) in self.pts)):
                out.append(q)
        return out

    def segments(self):
        links = {p: self.near(p) for p in self.pts}
        nodes = {p for p, l in links.items() if len(l) != 2}
        segs, seen = [], set()
        for s in sorted(nodes):
            for q in links[s]:
                if (s, q) in seen:
                    continue
                path = [s, q]
                while path[-1] not in nodes:
                    a, b = links[path[-1]]
                    path.append(b if a == path[-2] else a)
                seen.add((path[-1], path[-2]))
                segs.append(path)
        used = {p for s in segs for p in s} | nodes
        for s in sorted(self.pts - used):               # uzavřené smyčky bez uzlu
            if s in used:
                continue
            path = [s, links[s][0]]
            while path[-1] != s:
                a, b = links[path[-1]]
                path.append(b if a == path[-2] else a)
            used.update(path)
            segs.append(path)
        return links, segs

    def prune(self, length):
        """Krátké výrůstky pryč, zbytek vrátí jako úseky."""
        for _ in range(3):
            links, segs = self.segments()
            spurs = [s for s in segs if len(s) < length
                     and (len(links[s[0]]) == 1) != (len(links[s[-1]]) == 1)]
            if not spurs:
                break
            for s in spurs:
                self.pts.difference_update(p for p in s if len(links[p]) <= 2)
        return self.segments()[1]


def _heading(seg, end):
    s = seg if end == 0 else seg[::-1]
    a, b = s[0], s[min(6, len(s) - 1)]
    d = np.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    return (b[0] - a[0]) / d, (b[1] - a[1]) / d


def _join(segs):
    """V křižovatkách spojí vždy dva nejpřímější úseky do jedné čáry."""
    at = {}
    for i, s in enumerate(segs):
        if s[0] != s[-1]:
            at.setdefault(s[0], []).append((i, 0))
            at.setdefault(s[-1], []).append((i, 1))
    link = {}
    for ends in at.values():
        pairs = []
        for a in range(len(ends)):
            for b in range(a + 1, len(ends)):
                u, v = _heading(segs[ends[a][0]], ends[a][1]), _heading(segs[ends[b][0]], ends[b][1])
                c = u[0] * v[0] + u[1] * v[1]
                if c < -0.3:
                    pairs.append((c, ends[a], ends[b]))
        for _, a, b in sorted(pairs):
            if a not in link and b not in link:
                link[a], link[b] = b, a
    out, used = [], set()

    def walk(i, start):
        line = []
        while i not in used:
            used.add(i)
            s = segs[i] if start == 0 else segs[i][::-1]
            line += s if not line else s[1:]
            nxt = link.get((i, 1 - start))
            if nxt is None:
                break
            i, start = nxt
        return line

    for i in range(len(segs)):                          # nejdřív čáry s volným koncem
        for end in (0, 1):
            if i not in used and (i, end) not in link:
                out.append(walk(i, end))
    for i in range(len(segs)):
        if i not in used:
            out.append(walk(i, 0))
    return out


def _at(a, pts):
    return ndi.map_coordinates(a, np.moveaxis(pts, -1, 0), order=1, mode="nearest")


def _cliffs(z, gx, gy, mask, towers, mm):
    """[(body N×2 v buňkách, výška stěny)], spád vpravo."""
    if not mask.any():
        return []
    keep_off = ndi.binary_dilation(towers, CROSS, iterations=max(1, round(0.12 * mm)))
    band = mask.astype(float)
    k = np.arange(-SEARCH, SEARCH + 0.25, 0.5)
    mid = len(k) // 2
    out = []
    for seg in _join(_Skeleton(mask).prune(SPUR_MM * mm)):
        if len(seg) < 4:
            continue
        closed = seg[0] == seg[-1]
        mode = "wrap" if closed else "nearest"
        a = np.array(seg[:-1] if closed else seg, float)
        a = ndi.gaussian_filter1d(a, 2.0, axis=0, mode=mode)
        up = np.column_stack([_at(gx, a), _at(gy, a)])
        up /= np.hypot(up[:, 0], up[:, 1])[:, None] + 1e-6
        up = ndi.gaussian_filter1d(up, 3.0, axis=0, mode=mode)
        up /= np.hypot(up[:, 0], up[:, 1])[:, None] + 1e-6

        # řez po spádnici: kde strmý pás nahoře a dole končí
        cut = a[:, None] + up[:, None] * k[None, :, None]
        steep, zz = _at(band, cut) > 0.5, _at(z, cut)
        hi, lo = np.full(len(a), mid), np.full(len(a), mid)
        for row in range(len(a)):
            while hi[row] < len(k) - 1 and steep[row, hi[row]]:
                hi[row] += 1
            while lo[row] > 0 and steep[row, lo[row]]:
                lo[row] -= 1
        row = np.arange(len(a))
        height = zz[row, np.minimum(hi + 2, len(k) - 1)] - zz[row, np.maximum(lo - 2, 0)]
        shift = ndi.gaussian_filter1d(0.6 * k[hi], 3.0, mode=mode)
        a = ndi.gaussian_filter1d(a + up * shift[:, None], 1.5, axis=0, mode=mode)
        if closed:
            a, up = np.vstack([a, a[:1]]), np.vstack([up, up[:1]])
            height = np.append(height, height[0])

        t = np.gradient(a, axis=0)
        if np.median(t[:, 0] * up[:, 1] - t[:, 1] * up[:, 0]) < 0:     # nahoru má být vlevo
            a, height = a[::-1], height[::-1]
        # do věží sráz nevede
        i, j = (np.clip(np.round(a[:, d]).astype(int), 0, z.shape[d] - 1) for d in (0, 1))
        free = ~keep_off[i, j]
        edges = np.flatnonzero(np.diff(np.concatenate([[0], free.astype(int), [0]])))
        for s, e in zip(edges[::2], edges[1::2]):
            part = a[s:e]
            if len(part) < 2:
                continue
            length = np.hypot(*np.diff(part, axis=0).T).sum()
            h = float(np.median(height[s:e]))
            if length >= CLIFF_MIN_MM * mm and h >= CLIFF_MIN_H:
                out.append((part, h))
    return out


def rock_layers(z, x0, y0, threshold_deg=54.0, scale=10_000):
    """Skály z terénu `z[i, j]` po 1 m (i na východ, j na sever; NaN = bez dat),
    bod [0, 0] leží na (x0, y0). GeoDataFrame se sloupci class_name, sym_key."""
    columns = ["class_name", "sym_key", "geometry"]
    empty = gpd.GeoDataFrame(columns=columns)
    nodata = ~np.isfinite(z)
    if nodata.all() or min(z.shape) < 5:
        return empty
    if nodata.any():                    # nejbližší výška, ať na okraji dat nevznikne propast
        z = z[tuple(ndi.distance_transform_edt(nodata, return_distances=False, return_indices=True))]
    z = ndi.gaussian_filter(z, 0.6, mode="nearest")
    gx, gy = np.gradient(z)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    if nodata.any():
        slope[ndi.binary_dilation(nodata, CROSS, iterations=4)] = 0.0
    slope[[0, 1, -2, -1]] = 0.0
    slope[:, [0, 1, -2, -1]] = 0.0
    steep = slope > threshold_deg
    if not steep.any():
        return empty

    # jen okolí strmých míst
    box = tuple(slice(max(int(v.min()) - MARGIN, 0), int(v.max()) + MARGIN + 1) for v in np.nonzero(steep))
    z, gx, gy, slope, steep = (a[box] for a in (z, gx, gy, slope, steep))
    x0, y0 = x0 + box[0].start * CELL, y0 + box[1].start * CELL
    mm = _mm(scale)

    towers, city = _towers(z, (gx, gy), steep, slope, threshold_deg, mm)
    g = lambda a: ndi.gaussian_filter(a, 2.0, mode="nearest")
    one_way = np.hypot(g(gx), g(gy)) / (g(np.hypot(gx, gy)) + 1e-6) > COHERENCE
    mask = steep & one_way & ~city & ~ndi.binary_dilation(towers, CROSS, iterations=3)
    mask = _drop_small(ndi.binary_closing(mask, CROSS), 12)
    mask = ~_drop_small(~mask, 60) & ~towers
    cliffs = _cliffs(z, gx, gy, mask, towers, mm)

    high = 2.0 if is_sprint(scale) else 3.0              # nepřekonatelný sráz
    rows = [("Skalni_vez", "sym206", affine_transform(p, [CELL, 0, 0, CELL, x0, y0]))
            for p in _tower_polygons(towers, mm) for p in getattr(p, "geoms", [p]) if not p.is_empty]
    rows += [("Sraz", "sym201" if h >= high else "sym202",
              LineString(a * CELL + (x0, y0)).simplify(0.2)) for a, h in cliffs]
    return gpd.GeoDataFrame(rows, columns=columns) if rows else empty

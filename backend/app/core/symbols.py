"""
symbols.py — načítání symbols*.xml a vykreslování mapových znaků.

XML soubory generuje tools/build_symbols.py z rozměrů v normách (v mm).
Jednotky v XML:
  body (pt)      tloušťky čar, čárkování, průměry teček, rozteče rastrů a šraf
  metry v terénu tvary bodových znaků a vzory podél čar (příčky, tečky)
"""
import os
import re
import xml.etree.ElementTree as ET
from ast import literal_eval
import matplotlib
import numpy as np
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.transforms import Affine2D
from matplotlib.patches import PathPatch
import geopandas as gpd
from shapely import affinity, contains_xy, prepare
from shapely.geometry import LineString, MultiLineString
from shapely.ops import substring, unary_union

try:
    from svgpath2mpl import parse_path
except ImportError:
    parse_path = None


# Matplotlib jinak čárkování násobí tloušťkou čáry — v XML jsou délky čárek
# a mezer skutečné, takže by všechny přerušované čáry vyšly špatně dlouhé.
matplotlib.rcParams["lines.scale_dashes"] = False

CUSTOM_PLOT_KEYS = frozenset([
    "dotsize", "dotdistance", "dotcolor", "dotangle", "dotpattern", "dottile", "dotpolygon",
    "hatchdistance", "hatchcolor", "hatchwidth", "hatchstyle", "hatchangle",
    "hatchcross", "hatchstagger", "taper",
])
# Podřízené prvky symbolu → předpona, pod kterou se jejich atributy uloží
_SUB_STYLES = {"style_ticks": "tick_", "style_dots": "dots_", "style_area": "area_"}


def _strip_custom_keys(props: dict):
    for k in list(props):
        if k in CUSTOM_PLOT_KEYS or k.startswith(tuple(_SUB_STYLES.values())):
            del props[k]


def _take_prefixed(props: dict, prefix: str) -> dict:
    """Vyjme z props klíče s předponou a vrátí je bez ní."""
    return {k[len(prefix):]: props.pop(k) for k in list(props) if k.startswith(prefix)}


def pt2m(pt, scale=10_000):
    return pt * 0.0254 / 72 * scale


class SymbolLibrary:
    def __init__(self, xml_path: str):
        self._lib = {}
        self._load(xml_path)

    def _load(self, xml_path: str):
        if not os.path.exists(xml_path):
            print(f"[symbols] Soubor {xml_path} nenalezen.")
            return
        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()
            for symbol in root.findall("symbol"):
                sid = symbol.get("id")
                stype = symbol.get("type")
                if not sid:
                    continue
                style_elem = symbol.find("style")
                props = style_elem.attrib.copy() if style_elem is not None else {}
                for tag, prefix in _SUB_STYLES.items():
                    elem = symbol.find(tag)
                    if elem is not None:
                        for k, v in elem.attrib.items():
                            props[prefix + k] = v
                clean = {}
                for k, v in props.items():
                    val = str(v).strip()
                    if val.startswith("("):
                        try:
                            clean[k] = literal_eval(val)
                            continue
                        except Exception:
                            pass
                    try:
                        clean[k] = float(val.replace(",", "."))
                        continue
                    except ValueError:
                        pass
                    clean[k] = val

                path_obj = None
                path_d = None
                path_elem = symbol.find("path")
                if path_elem is not None and parse_path is not None:
                    path_d = path_elem.get("d")
                    if path_d:
                        try:
                            path_obj = parse_path(path_d)
                            # Počátek souřadnic = těžiště znaku podle normy
                            path_obj.vertices[:, 1] *= -1
                        except Exception as e:
                            print(f"[symbols] Path parse chyba {sid}: {e}")
                            path_obj = None

                self._lib[sid] = {
                    "type": stype,
                    "props": clean,
                    "path": path_obj,
                    "path_d": path_d,
                }
            print(f"[symbols] Načteno {len(self._lib)} symbolů z {xml_path}")
        except Exception as e:
            print(f"[symbols] Chyba načítání XML: {e}")

    def get(self, key: str) -> dict | None:
        return self._lib.get(key)

    def has(self, key: str) -> bool:
        return key in self._lib

    def items(self):
        return self._lib.items()


# Pořadí barev podle klíče (zdola): plochy, zpevněné plochy, hnědá, voda, modré
# linie, zelené body, černá. Číslo z volání řadí jen znaky téže barvy.
# Stejné pořadí má náhled — frontend/src/mapOrder.js.
# Odchylka od klíče: budovy a vodní plochy jsou nad vrstevnicemi (vrstevnice se
# přes ně nekreslí) a široká silnice nad užšími, které do ní vedou.
_ORDER = {
    0: "213 214 302 307 308 310 408 412",
    1: "501",
    2: "101 102 103 104 105 106 107 108 109 110 111 112 113 114 115",
    3: "301",
    4: "303 304 305 306 309 311 312 313",
    5: "410 417 418 419",
}
_BAND = {code: band for band, codes in _ORDER.items() for code in codes.split()}
_BLACK = 6
_BRIDGE_Z = 60


def draw_order(sym_key: str, zorder: float, scale: float = 10_000) -> float:
    """Pořadí znaku v mapě: barva podle klíče, uvnitř barvy `zorder` z volání."""
    code = sym_key.removeprefix("sym")[:3]
    if zorder >= _BRIDGE_Z:                              # mosty a vedení nade vším
        return 700 + zorder
    if zorder < 10 and code != "416":                    # plochy porostu a 520
        return zorder
    if scale <= 5_000 and code in ("503", "505"):        # ve sprintu jsou hnědé
        return 100 + zorder
    return 100 * _BAND.get(code, _BLACK) + zorder


def plot_symbol(ax, sym_key: str, gdf: gpd.GeoDataFrame,
                zorder: float, sym_library: SymbolLibrary,
                current_crs: str = "EPSG:5514",
                dmr_grid=None, grid_x=None, grid_y=None,
                scale: float = 10_000):
    """Vykreslí GeoDataFrame pomocí mapového znaku ze sym_library."""
    if gdf is None or gdf.empty:
        return
    zorder = draw_order(sym_key, zorder, scale)

    sym_data = sym_library.get(sym_key) if sym_library else None

    # Fallback — bez symbolu jen nakreslíme čáru/polygon základní barvou
    if sym_data is None:
        try:
            gdf.plot(ax=ax, zorder=zorder)
        except Exception:
            pass
        return

    sym_type = sym_data.get("type")
    sym_path = sym_data.get("path")
    sym_props = sym_data.get("props", {}).copy()

    if "solid_capstyle" in sym_props:
        sym_props["capstyle"] = sym_props.pop("solid_capstyle")

    # Bodové symboly (SVG path) — souřadnice v XML jsou přímo v mapových metrech
    if sym_type == "point" and sym_path is not None:
        # Znak s vlastním stylem pro plochy (523): polygon se kreslí v půdorysu
        area_style = _take_prefixed(sym_props, "area_")
        if area_style:
            areas = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
            if not areas.empty:
                areas.plot(ax=ax, zorder=zorder, **area_style)
        _strip_custom_keys(sym_props)
        for geom in gdf.geometry:
            pts_list = []
            if geom is None or geom.is_empty:
                continue
            if geom.geom_type == "Point":
                pts_list.append((geom.x, geom.y))
            elif geom.geom_type == "MultiPoint":
                pts_list.extend([(p.x, p.y) for p in geom.geoms])
            for x, y in pts_list:
                t = Affine2D().translate(x, y) + ax.transData
                patch = PathPatch(sym_path, transform=t, zorder=zorder, **sym_props)
                ax.add_patch(patch)
        return

    # Šrafy
    if "hatchdistance" in sym_props:
        _plot_hatch(ax, gdf, sym_props, zorder, scale=scale)
        return

    # Rastr teček nebo trojúhelníků
    if "dotdistance" in sym_props or "dottile" in sym_props:
        _plot_dots(ax, gdf, sym_props, zorder, scale=scale)
        return

    # Čára, případně s příčkami a tečkami
    ticks = _take_prefixed(sym_props, "tick_")
    dots = _take_prefixed(sym_props, "dots_")
    taper = sym_props.get("taper")
    _strip_custom_keys(sym_props)
    try:
        if taper:
            _plot_tapered(ax, gdf, sym_props, zorder, float(taper), scale)
        else:
            gdf.plot(ax=ax, zorder=zorder, **sym_props)
    except Exception as e:
        print(f"[symbols] Chyba kreslení {sym_key}: {e}")
    if ticks or dots:
        downhill = _downhill_side(dmr_grid, grid_x, grid_y)
        if ticks:
            _plot_ticks(ax, gdf, ticks, zorder, downhill)
        if dots:
            _plot_line_dots(ax, gdf, dots, zorder, downhill, scale)


# ---------------------------------------------------------------------------
# Plošné výplně
# ---------------------------------------------------------------------------

def _union(gdf):
    try:
        return unary_union(list(gdf.geometry))
    except Exception:
        return unary_union(list(gdf.geometry.buffer(0)))


def _rotate_xy(x, y, angle_deg):
    a = np.radians(angle_deg)
    return x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a)


def _plot_hatch(ax, gdf, props, zorder, scale: float = 10_000):
    """Výplň rovnoběžnými čarami.

    hatchangle   úhel od vodorovné (0 = bažiny, 90 = podrost 407/409)
    hatchcross   1 = mřížka, druhá sada čar kolmo na první (709)
    hatchstagger 1 = čárky v sousedních řadách posunuté o půl periody (310, 414)
    """
    distance = float(props.pop("hatchdistance"))
    color = props.pop("hatchcolor")
    width = props.pop("hatchwidth")
    style = props.pop("hatchstyle", "solid")
    angle = float(props.pop("hatchangle", 0) or 0)
    stagger = bool(props.pop("hatchstagger", 0))
    angles = [angle, angle + 90] if props.pop("hatchcross", 0) else [angle]
    _strip_custom_keys(props)
    # Na plné výplni (414) musí být šrafa nad ní, jinak zůstává pod obrysem
    hatch_z = zorder - 0.1 if props.get("facecolor", "none") == "none" else zorder + 0.1
    gdf.plot(ax=ax, zorder=zorder, **props)
    area = _union(gdf)
    step = pt2m(distance, scale)
    if area.is_empty or not step:
        return

    for ang in angles:
        # Šrafa se počítá vodorovně v pootočeném prostoru a pak se otočí zpět;
        # počátek je pevný (0, 0), ať na sebe sousední plochy navazují
        work = affinity.rotate(area, -ang, origin=(0, 0)) if ang else area
        minx, miny, maxx, maxy = work.bounds
        rows = np.arange(np.floor(miny / step), np.ceil(maxy / step) + 1)
        clipped = MultiLineString(
            [LineString([(minx - 1, k * step), (maxx + 1, k * step)]) for k in rows]
        ).intersection(work)
        segs = [np.asarray(g.coords) for g in getattr(clipped, "geoms", [clipped])
                if g.geom_type == "LineString" and not g.is_empty]
        if not segs:
            continue
        segs = [np.array([[xy[:, 0].min(), xy[0, 1]], [xy[:, 0].max(), xy[0, 1]]]) for xy in segs]
        if isinstance(style, tuple):
            # Fáze čárkování podle polohy v terénu, ne podle začátku úsečky
            pattern = style[1]
            period = sum(pattern)
            m_per_pt = pt2m(1, scale)
            linestyles = []
            for xy in segs:
                shift = period / 2 if stagger and round(xy[0, 1] / step) % 2 else 0
                linestyles.append(((xy[0, 0] / m_per_pt - shift) % period, pattern))
        else:
            linestyles = style
        if ang:
            segs = [np.column_stack(_rotate_xy(xy[:, 0], xy[:, 1], ang)) for xy in segs]
        ax.add_collection(LineCollection(
            segs, colors=color, linewidths=width, linestyles=linestyles,
            capstyle="butt", zorder=hatch_z), autolim=False)


def _plot_dots(ax, gdf, props, zorder, scale: float = 10_000):
    """Výplň tečkami (průměr dotsize) nebo mnohoúhelníky (dotpolygon).

    dotdistance + dotangle   pravidelná čtvercová síť, 45 = pootočená (402, 213…)
    dottile + dotpattern     opakující se dlaždice s „náhodně“ rozmístěnými
                             prvky (x, y, natočení ve stupních) — 113, 208, 210…
    """
    distance = props.pop("dotdistance", None)
    angle = float(props.pop("dotangle", 0) or 0)
    tile = props.pop("dottile", None)
    pattern = props.pop("dotpattern", None)
    size = props.pop("dotsize", None)
    polygon = props.pop("dotpolygon", None)
    color = props.pop("dotcolor")
    _strip_custom_keys(props)
    gdf.plot(ax=ax, zorder=zorder, **props)
    area = _union(gdf)
    if area.is_empty:
        return

    if pattern is None:
        tile, pattern = (distance, distance), ((0, 0, 0),)
    pattern = np.asarray(pattern, dtype=float)
    tile_w, tile_h = pt2m(tile[0], scale), pt2m(tile[1], scale)
    if not tile_w or not tile_h:
        return
    minx, miny, maxx, maxy = area.bounds
    cx, cy = _rotate_xy(np.array([minx, minx, maxx, maxx]),
                        np.array([miny, maxy, miny, maxy]), -angle)
    # Síť ukotvená v (0, 0), aby na sebe sousední plochy navazovaly
    ox = np.arange(np.floor(cx.min() / tile_w), np.ceil(cx.max() / tile_w) + 1) * tile_w
    oy = np.arange(np.floor(cy.min() / tile_h), np.ceil(cy.max() / tile_h) + 1) * tile_h
    gx, gy = np.meshgrid(ox, oy)
    fx = (gx.ravel()[:, None] + pt2m(pattern[:, 0], scale)).ravel()
    fy = (gy.ravel()[:, None] + pt2m(pattern[:, 1], scale)).ravel()
    rot = np.tile(pattern[:, 2], gx.size)
    fx, fy = _rotate_xy(fx, fy, angle)
    prepare(area)
    inside = contains_xy(area, fx, fy)
    if not inside.any():
        return
    fx, fy, rot = fx[inside], fy[inside], rot[inside]

    if polygon is not None:
        shape = pt2m(np.asarray(polygon, dtype=float), scale)
        a = np.radians(rot)
        vx = np.outer(np.cos(a), shape[:, 0]) - np.outer(np.sin(a), shape[:, 1]) + fx[:, None]
        vy = np.outer(np.sin(a), shape[:, 0]) + np.outer(np.cos(a), shape[:, 1]) + fy[:, None]
        ax.add_collection(PolyCollection(np.stack([vx, vy], axis=-1), facecolors=color,
                                         edgecolors="none", zorder=zorder + 0.1), autolim=False)
    else:
        _scatter_discs(ax, fx, fy, size, color, zorder + 0.1)


def _scatter_discs(ax, x, y, diameter_pt, color, zorder):
    """Plné kroužky o přesném průměru v bodech (s = průměr²)."""
    ax.scatter(x, y, marker="o", s=float(diameter_pt) ** 2, color=color,
               linewidths=0, edgecolors="none", zorder=zorder)


# ---------------------------------------------------------------------------
# Vzory podél čar
# ---------------------------------------------------------------------------

def _line_parts(gdf):
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        for line in getattr(geom, "geoms", [geom]):
            if line.geom_type in ("LineString", "LinearRing") and line.length > 0:
                yield line


def _points_along(line, dists):
    """Body ve vzdálenostech `dists` od začátku čáry a jednotkové tečny v nich."""
    xy = np.asarray(line.coords)[:, :2]
    d = np.diff(xy, axis=0)
    seg = np.hypot(d[:, 0], d[:, 1])
    keep = seg > 0
    d, seg, start = d[keep], seg[keep], xy[:-1][keep]
    cum = np.concatenate([[0], np.cumsum(seg)])
    i = np.clip(np.searchsorted(cum, dists, side="right") - 1, 0, len(seg) - 1)
    tangent = d[i] / seg[i, None]
    return start[i] + tangent * (dists - cum[i])[:, None], tangent


def _marks_at(line, spacing, start):
    """Vzdálenosti značek podél čáry; krátká čára dostane aspoň jednu doprostřed."""
    dists = np.arange(start, line.length, spacing)
    return dists if len(dists) else np.array([line.length / 2])


def _downhill_side(dmr_grid, grid_x, grid_y):
    """Vrátí funkci (body, tečny) → ±1: na kterou stranu čáry klesá terén
    (+1 = vpravo ve směru kreslení). Bez výškového modelu vždy vpravo."""
    if dmr_grid is None or grid_x is None or grid_y is None:
        return lambda pts, tan: np.ones(len(pts))
    grad_x, grad_y = np.gradient(dmr_grid)
    nx, ny = dmr_grid.shape
    x0, y0 = grid_x.min(), grid_y.min()
    px = (grid_x.max() - x0) / max(nx - 1, 1)
    py = (grid_y.max() - y0) / max(ny - 1, 1)

    def side(pts, tan):
        ix = ((pts[:, 0] - x0) / px).astype(int)
        iy = ((pts[:, 1] - y0) / py).astype(int)
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        ix, iy = np.where(ok, ix, 0), np.where(ok, iy, 0)
        # sklon terénu ve směru pravé normály; NaN a rovina → vpravo
        rise = tan[:, 1] * grad_x[ix, iy] / px - tan[:, 0] * grad_y[ix, iy] / py
        return np.where(ok & (rise > 0), -1.0, 1.0)

    return side


def _plot_ticks(ax, gdf, style, zorder, downhill):
    """Příčky podél čáry (srázy, ploty, vedení, 528/529).

    spacing, start  rozteč a vzdálenost první příčky (m)
    segments        úsečky jedné příčky (podél1, kolmo1, podél2, kolmo2) v m;
                    kladná kolmice míří po svahu, bez terénu vpravo
    at="vertices"   příčky v lomových bodech čáry místo pravidelné rozteče
    """
    segments = np.asarray(style["segments"], dtype=float).reshape(-1, 4)
    out = []
    for line in _line_parts(gdf):
        if style.get("at") == "vertices":
            xy = np.asarray(line.simplify(0).coords)[:, :2]
            seg = np.diff(xy, axis=0)
            unit = seg / np.hypot(seg[:, 0], seg[:, 1])[:, None]
            tan = np.vstack([unit[:1], unit[:-1] + unit[1:], unit[-1:]])
            norm = np.hypot(tan[:, 0], tan[:, 1])[:, None]
            tan = np.where(norm > 1e-9, tan / np.maximum(norm, 1e-9), np.vstack([unit, unit[-1:]]))
            pts = xy
        else:
            spacing = float(style["spacing"])
            pts, tan = _points_along(
                line, _marks_at(line, spacing, float(style.get("start", spacing / 2))))
        nrm = np.column_stack([tan[:, 1], -tan[:, 0]]) * downhill(pts, tan)[:, None]
        for a1, n1, a2, n2 in segments:
            out.append(np.stack([pts + tan * a1 + nrm * n1, pts + tan * a2 + nrm * n2], axis=1))
    if out:
        ax.add_collection(LineCollection(
            np.concatenate(out), colors=style.get("color", "black"),
            linewidths=float(style["linewidth"]), capstyle="butt", zorder=zorder), autolim=False)


def _plot_line_dots(ax, gdf, style, zorder, downhill, scale):
    """Tečky podél čáry (valy, zdi). `offsets` = posuny teček ve skupině (m),
    half=1 kreslí jen půlkruh na straně po svahu (105.2, 513.2)."""
    spacing = float(style["spacing"])
    start = float(style.get("start", spacing / 2))
    offsets = np.atleast_1d(style.get("offsets", 0.0)).astype(float)
    pts, sides, tans = [], [], []
    for line in _line_parts(gdf):
        dists = (_marks_at(line, spacing, start)[:, None] + offsets).ravel()
        p, t = _points_along(line, dists[(dists >= 0) & (dists <= line.length)])
        pts.append(p), tans.append(t), sides.append(downhill(p, t))
    if not pts:
        return
    pts, tans, sides = np.concatenate(pts), np.concatenate(tans), np.concatenate(sides)
    if not style.get("half"):
        _scatter_discs(ax, pts[:, 0], pts[:, 1], style["diameter"], style["color"], zorder)
        return
    r = pt2m(float(style["diameter"]) / 2, scale)
    a = np.linspace(0, np.pi, 17)
    nrm = np.column_stack([tans[:, 1], -tans[:, 0]]) * sides[:, None]
    polys = (pts[:, None, :] + r * np.cos(a)[None, :, None] * tans[:, None, :]
             + r * np.sin(a)[None, :, None] * nrm[:, None, :])
    ax.add_collection(PolyCollection(polys, facecolors=style["color"], edgecolors="none",
                                     zorder=zorder), autolim=False)


def _plot_tapered(ax, gdf, props, zorder, taper, scale):
    """Čára, která se na obou koncích v délce `taper` (m) zužuje do špičky (107)."""
    half = pt2m(float(props["linewidth"]), scale) / 2
    middle, tips = [], []
    for line in _line_parts(gdf):
        if line.is_ring:
            middle.append(line)
            continue
        t = min(taper, line.length / 2)
        if line.length > 2 * t:
            middle.append(substring(line, t, line.length - t))
        for d in (np.linspace(0, t, 9), line.length - np.linspace(0, t, 9)):
            pts, tan = _points_along(line, d)
            nrm = np.column_stack([-tan[:, 1], tan[:, 0]]) * (half * np.linspace(0, 1, 9))[:, None]
            tips.append(np.vstack([pts + nrm, (pts - nrm)[::-1]]))
    if middle:
        gpd.GeoSeries(middle).plot(ax=ax, zorder=zorder, **props)
    if tips:
        ax.add_collection(PolyCollection(tips, facecolors=props.get("color", "black"),
                                         edgecolors="none", zorder=zorder), autolim=False)

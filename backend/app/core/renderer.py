"""
renderer.py — generování vrstevnic, vykreslení vektorových vrstev,
sestavení matplotlib figury a export do PNG + world file.
Přepsáno z OMapMaker_v7.py bez tkinter závislostí.
"""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")   # bez GUI!
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.transforms import Affine2D
from matplotlib.patches import PathPatch, Polygon as MplPolygon
from skimage import measure
from shapely.geometry import (
    LineString, MultiLineString, Polygon, MultiPolygon,
    box, Point, MultiPoint,
)
from shapely.ops import unary_union
from shapely import affinity
import geopandas as gpd
import pandas as pd
from scipy.ndimage import distance_transform_edt, map_coordinates
from pyproj import Transformer

from .symbols import SymbolLibrary, plot_symbol
from .exporter import _oom_isom_code


SCALE_DEFAULT = 10000

# Rozlišení PNG. 600 DPI je běžný strop pro tisk OB map; dřív 1000 DPI
# (A4 = 96 Mpx, A3 = 193 Mpx) — ~3× víc pixelů bez viditelného přínosu.
PNG_DPI = int(os.environ.get("PNG_DPI", "600"))
# Náhled pro web (pravý panel) — delší strana v pixelech
PREVIEW_MAX_PX = 1600


def in2m(inch, scale=10_000):
    return inch * 0.0254 * scale


def pt2m(pt, scale=10_000):
    return pt * 0.0003527 * scale


# ---------------------------------------------------------------------------
# Contour generation
# ---------------------------------------------------------------------------

def _generate_contours_for_levels(padded_grid, levels, transform_info, clip_geom):
    """Vrátí GeoDataFrame liniových vrstevnic pro dané výšky."""
    min_x, min_y, px_step_x, px_step_y, pad = transform_info
    lines, elevs = [], []
    for level in levels:
        contours = measure.find_contours(padded_grid, level)
        for contour in contours:
            x_coords = min_x + (contour[:, 0] - pad) * px_step_x
            y_coords = min_y + (contour[:, 1] - pad) * px_step_y
            if len(x_coords) > 2:
                lines.append(LineString(np.column_stack((x_coords, y_coords))))
                elevs.append(float(level))
    if not lines:
        return gpd.GeoDataFrame({"elev": []}, geometry=[], crs=None)
    # elev = výška vrstevnice; potřebuje ji find_slope_lines (prohlubeň vs. kupa)
    gdf = gpd.GeoDataFrame({"elev": elevs}, geometry=lines)
    if clip_geom is not None:
        try:
            gdf = gpd.clip(gdf, clip_geom)
        except Exception:
            pass
    return gdf


# Pomocné vrstevnice (ISOM 103): jen kde tvar terénu z běžných vrstevnic nevyplývá.
# Hodnoty jsou metry v terénu pro 1:15 000 (základ ISOM), pro sprint se zmenší.
FORM_LINE_SHIFT_M = 8.0        # o kolik se čára musí aspoň jednou odchýlit od očekávané polohy
FORM_LINE_SHIFT_KEEP_M = 3.0   # ... a po jaké odchylce ještě pokračuje
FORM_LINE_MIN_GAP_M = 20.0     # menší rozestup vrstevnic → čára by se mezi ně nevešla
FORM_LINE_JOIN_M = 15.0        # kratší přerušení se překlenou, ať nevznikají útržky
FORM_LINE_REACH_M = 60.0       # vzdálenější vrstevnice už očekávaný tvar neurčuje
FORM_LINE_RING_M = 150.0       # větší uzavřená čára se posuzuje po úsecích jako otevřená


def _form_line_shift(dem, px, interval):
    """
    O kolik metrů v terénu je bod posunutý proti místu, kde by ho čtenář čekal
    podle sousedních vrstevnic (rovnoměrný sklon mezi nimi), a rozestup těch
    vrstevnic. Vrací (shift, gap) ve tvaru `dem`.
    """
    valid = np.isfinite(dem)
    shift, gap = np.zeros(dem.shape), np.zeros(dem.shape)
    if not valid.any():
        return shift, gap
    band = np.where(valid, np.floor(np.where(valid, dem, 0) / interval), np.nan)
    # vzdálenost k místu bez dat — tam průběh sousední vrstevnice neznáme
    edge = distance_transform_edt(np.pad(valid, 1))[1:-1, 1:-1] * px
    far = FORM_LINE_REACH_M
    for k in np.unique(band[valid]):
        sel = band == k
        dist = []
        for other in (band < k, band > k):
            dist.append(np.minimum(distance_transform_edt(~other)[sel] * px, far)
                        if other.any() else np.full(int(sel.sum()), far))
        lo, hi = dist
        total = lo + hi
        frac = dem[sel] / interval - k
        d = np.abs(frac - lo / total) * np.minimum(total, far)
        d[np.maximum(lo, hi) > edge[sel]] = 0.0
        shift[sel], gap[sel] = d, total
    return shift, gap


def _select_form_lines(gdf, dem, origin, step, interval, terrain_factor=1.0):
    """
    Z vrstevnic v polovině intervalu vybere jen úseky, které říkají něco navíc
    (ISOM 103: ne jako mezivrstevnice). Uzavřené kroužky na plochých kupách a ve
    sníženinách zůstávají celé. Délku a velikost hlídá až prune_contours.
    """
    if gdf.empty:
        return gdf
    coarse = max(1, int(round(2.0 * terrain_factor / step)))   # 2 m stačí, je to řádově rychlejší
    px = step * coarse
    shift, gap = _form_line_shift(dem[::coarse, ::coarse], px / terrain_factor, interval)

    lines, elevs = [], []
    gdf = gdf.explode(index_parts=False, ignore_index=True)
    for line, elev in zip(gdf.geometry, gdf["elev"]):
        if line.geom_type != "LineString" or len(line.coords) < 3:
            continue
        xy = np.asarray(line.coords)
        at = [(xy[:, 0] - origin[0]) / px, (xy[:, 1] - origin[1]) / px]
        s = map_coordinates(shift, at, order=1, mode="nearest")
        g = map_coordinates(gap, at, order=1, mode="nearest")
        if line.is_closed:
            size = np.ptp(xy, axis=0).max() / terrain_factor
            if size < FORM_LINE_RING_M and line.length / terrain_factor < 2 * FORM_LINE_RING_M:
                if np.median(g) >= FORM_LINE_MIN_GAP_M:
                    lines.append(line)
                    elevs.append(elev)
                continue
        ok = (s >= FORM_LINE_SHIFT_KEEP_M) & (g >= FORM_LINE_MIN_GAP_M)
        if not ok.any():
            continue
        if line.is_closed and not ok.all():
            # začátek kruhu mimo vybraný úsek, ať ho nerozdělí na dva
            i0 = int(np.argmin(ok))
            xy = np.vstack([xy[i0:-1], xy[:i0 + 1]])
            s, ok = np.r_[s[i0:-1], s[:i0 + 1]], np.r_[ok[i0:-1], ok[:i0 + 1]]
        along = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))] / terrain_factor
        idx = np.flatnonzero(ok)
        breaks = np.flatnonzero(np.diff(along[idx]) > FORM_LINE_JOIN_M)
        for a, b in zip(np.r_[idx[0], idx[breaks + 1]], np.r_[idx[breaks], idx[-1]]):
            if b > a and s[a:b + 1].max() >= FORM_LINE_SHIFT_M:
                lines.append(LineString(xy[a:b + 1]))
                elevs.append(elev)
    if not lines:
        return gpd.GeoDataFrame({"elev": []}, geometry=[], crs=gdf.crs)
    return gpd.GeoDataFrame({"elev": elevs}, geometry=lines, crs=gdf.crs)


def generate_contour_layers(grid_x, grid_y, dmr_grid, clip_polygon=None,
                             progress_cb=None, interval=5.0, scale=15_000) -> dict:
    """
    Generuje vrstevnice (základní `interval` m, hlavní 5x interval, pomocné interval/2).
    Výchozí interval je 5 m (hlavní 25 m, pomocné 2.5 m) — zachováno jako default.

    `dmr_grid` — vyhlazený grid, ze kterého se čáry kreslí i vybírají pomocné.
    `scale` — měřítko, pro které platí rozměry ISOM (geo_ref.isom_scale).
    Vrátí dict: { 'base': GDF, 'major': GDF, 'minor': GDF }
    """
    interval = float(interval) if interval else 5.0
    major_interval = interval * 5
    minor_interval = interval / 2
    def _cb(msg):
        if progress_cb:
            progress_cb(msg)

    _cb("Generuji vrstevnice...")

    valid_mask = (dmr_grid > 0) & (~np.isnan(dmr_grid))
    dmr_plot = np.where(valid_mask, dmr_grid, np.nan)

    pad = 100
    dmr_padded = np.pad(dmr_plot, pad_width=pad, mode="edge")

    min_x, max_x = grid_x.min(), grid_x.max()
    min_y, max_y = grid_y.min(), grid_y.max()
    px_step_x = (max_x - min_x) / (grid_x.shape[0] - 1)
    px_step_y = (max_y - min_y) / (grid_y.shape[1] - 1)
    transform_info = (min_x, min_y, px_step_x, px_step_y, pad)

    clip_geom = clip_polygon if clip_polygon is not None else box(min_x, min_y, max_x, max_y)

    min_z = np.nanmin(dmr_plot)
    max_z = np.nanmax(dmr_plot)

    major_levels = np.arange(np.floor(min_z / major_interval) * major_interval,
                              np.ceil(max_z / major_interval) * major_interval + 1, major_interval)
    base_levels = np.arange(np.floor(min_z / interval) * interval,
                             np.ceil(max_z / interval) * interval + 1, interval)
    base_levels = np.setdiff1d(base_levels, major_levels)

    minor_levels = np.arange(np.floor(min_z / minor_interval) * minor_interval,
                              np.ceil(max_z / minor_interval) * minor_interval + 1, minor_interval)
    minor_levels = np.setdiff1d(minor_levels, np.union1d(major_levels, base_levels))

    # Pomocné vrstevnice jen tam, kde tvar z běžných vrstevnic nevyplývá
    minor = _select_form_lines(
        _generate_contours_for_levels(dmr_padded, minor_levels, transform_info, clip_geom),
        dmr_plot, (min_x, min_y), px_step_x, interval, terrain_factor=scale / 15_000)

    return {
        "base": _generate_contours_for_levels(dmr_padded, base_levels, transform_info, clip_geom),
        "major": _generate_contours_for_levels(dmr_padded, major_levels, transform_info, clip_geom),
        "minor": minor,
    }


# Minimální rozměry na mapě (mm): uzavřená vrstevnice / pomocná (ISOM 101, 103),
# otevřená pomocná = aspoň dvě čárky (2 × 2 mm + mezera). Platí pro měřítko z
# geo_ref.isom_scale — 1,1 mm je 16,5 m v terénu i na mapě 1:10 000.
MIN_CLOSED_MM = {"base": 0.9, "major": 0.9, "minor": 1.1}
MIN_OPEN_FORM_LINE_MM = 4.2


def prune_contours(contour_layers: dict, extent: tuple, scale=10_000) -> dict:
    """Vypustí vrstevnice pod minimálním rozměrem: malé uzavřené kroužky (šum;
    skutečné malé tvary kreslí bodové symboly 109/111) a krátké útržky pomocných.
    Čáry končící na okraji dlaždice zůstávají — pokračují v sousední."""
    minx, maxx, miny, maxy = extent
    out = {}
    for key, gdf in contour_layers.items():
        if gdf is None or gdf.empty:
            out[key] = gdf
            continue
        gdf = gdf.explode(index_parts=False, ignore_index=True)
        b = gdf.geometry.bounds
        closed = gdf.geometry.is_closed.to_numpy()
        size = np.maximum(b["maxx"] - b["minx"], b["maxy"] - b["miny"]).to_numpy()
        at_edge = ((b["minx"] < minx + 2) | (b["maxx"] > maxx - 2)
                   | (b["miny"] < miny + 2) | (b["maxy"] > maxy - 2)).to_numpy()
        keep = ~closed | (size >= MIN_CLOSED_MM[key] / 1000 * scale)
        if key == "minor":
            keep &= closed | at_edge | (gdf.length.to_numpy() >= MIN_OPEN_FORM_LINE_MM / 1000 * scale)
        out[key] = gdf[keep].reset_index(drop=True)
    return out


# ---------------------------------------------------------------------------
# Spádovky (ISOM 101.1 / 103.1)
# ---------------------------------------------------------------------------

SLOPE_TICK_MM = 0.47          # délka spádovky na mapě (OOM ISOM 2017-2: 101.1 i 103.1)
SLOPE_MIN_DIAMETER_MM = 1.0   # menší uzavřené prohlubně spádovku nedostanou (na mapě)


def find_slope_lines(contour_layers: dict, grid_x, grid_y, dem, scale=10_000,
                     min_diameter_m: float = 5.0) -> gpd.GeoDataFrame:
    """
    Spádovky jen tam, kde jsou potřeba: na uzavřených vrstevnicích, uvnitř
    kterých je terén NIŽŠÍ (jáma) — bez nich se taková vrstevnice čte jako
    kupa. Na kopcích, svazích a otevřených vrstevnicích se nekreslí.

    - jen nejvnitřnější uzavřená vrstevnice jámy (vnější kruhy pak čtenář
      odvodí sám), přes všechny vrstvy base/major/minor
    - jen jámy větší než `min_diameter_m` a než SLOPE_MIN_DIAMETER_MM na mapě
      (menší pokrývá bodový symbol prohlubně 111)
    - 1–3 čárky podle obvodu, kolmo na vrstevnici, směrem dovnitř (po spádu)

    `dem` = grid, ze kterého se vrstevnice kreslily (stejný tvar jako grid_x).
    Vrací GeoDataFrame krátkých úseček se sloupcem `layer` (base/major/minor).
    """
    from rasterio.features import rasterize
    from rasterio.transform import Affine
    from shapely.strtree import STRtree

    min_diam = max(float(min_diameter_m or 0), SLOPE_MIN_DIAMETER_MM / 1000 * scale)
    tick_len = SLOPE_TICK_MM / 1000 * scale

    xs = grid_x[:, 0]
    ys = grid_y[0, :]
    dx = (xs[-1] - xs[0]) / (len(xs) - 1)
    dy = (ys[-1] - ys[0]) / (len(ys) - 1)
    valid = np.isfinite(dem) & (dem > 0)

    pits = []   # (polygon, layer_key, ring)
    for layer_key in ("base", "major", "minor"):
        gdf = contour_layers.get(layer_key)
        if gdf is None or gdf.empty or "elev" not in gdf.columns:
            continue
        for ring, elev in zip(gdf.geometry, gdf["elev"]):
            if ring is None or ring.geom_type != "LineString" or not ring.is_closed:
                continue  # otevřená/oříznutá vrstevnice — směr spádu je z okolí jasný
            poly = Polygon(ring.coords)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty or 2 * np.sqrt(poly.area / np.pi) < min_diam:
                continue
            # Je uvnitř terén níž než vrstevnice? (buňky gridu uvnitř polygonu)
            x0, y0, x1, y1 = poly.bounds
            ix = np.where((xs >= x0) & (xs <= x1))[0]
            iy = np.where((ys >= y0) & (ys <= y1))[0]
            if ix.size == 0 or iy.size == 0:
                continue
            # Rasterizace místo testu každého pixelu proti každému vrcholu
            # (u vrstevnice kolem celého kopce to trvalo minuty)
            win = np.s_[ix[0]:ix[-1] + 1, iy[0]:iy[-1] + 1]
            inside = rasterize(
                [(poly, 1)], out_shape=(iy.size, ix.size), dtype=np.uint8,
                transform=Affine(dx, 0, xs[ix[0]] - dx / 2, 0, dy, ys[iy[0]] - dy / 2),
            ).T.astype(bool)
            vals = dem[win][inside & valid[win]]
            if vals.size < 4 or np.mean(vals) >= elev:
                continue
            pits.append((poly, layer_key, ring))

    if not pits:
        return gpd.GeoDataFrame({"layer": []}, geometry=[])

    # Nejvnitřnější: vyřadit jámu, která obsahuje jinou (menší) jámu
    polys = [p for p, _, _ in pits]
    tree = STRtree(polys)
    ticks, layers = [], []
    for i, (poly, layer_key, ring) in enumerate(pits):
        inner = [j for j in tree.query(poly, predicate="contains") if j != i]
        if any(polys[j].area < poly.area for j in inner):
            continue
        perim_mm = ring.length / scale * 1000
        n = 1 if perim_mm < 12 else (2 if perim_mm < 30 else 3)
        L = ring.length
        for k in range(n):
            s = (k + 0.5) / n * L
            p = ring.interpolate(s)
            a = ring.interpolate((s - 0.5) % L)
            b = ring.interpolate((s + 0.5) % L)
            tx, ty = b.x - a.x, b.y - a.y
            norm = np.hypot(tx, ty)
            if norm == 0:
                continue
            nx, ny = -ty / norm, tx / norm
            # normála musí mířit dovnitř jámy (po spádu)
            if not poly.contains(Point(p.x + nx * 0.5, p.y + ny * 0.5)):
                nx, ny = -nx, -ny
            ticks.append(LineString([(p.x, p.y), (p.x + nx * tick_len, p.y + ny * tick_len)]))
            layers.append(layer_key)

    return gpd.GeoDataFrame({"layer": layers}, geometry=ticks)


# ---------------------------------------------------------------------------
# Map figure setup
# ---------------------------------------------------------------------------

def setup_map_figure(extent, paper_format="A4 (Landscape)", scale=10_000):
    PAPER_SIZES_IN = {
        "A4 (Landscape)": (11.693, 8.268),
        "A4 (Portrait)": (8.268, 11.693),
        "A3 (Landscape)": (16.535, 11.693),
        "A3 (Portrait)": (11.693, 16.535),
    }
    minx_orig, maxx_orig, miny_orig, maxy_orig = extent

    if paper_format == "Data Extent":
        meters_per_inch = 0.0254 * scale
        fig_w = (maxx_orig - minx_orig) / meters_per_inch
        fig_h = (maxy_orig - miny_orig) / meters_per_inch
        minx, maxx, miny, maxy = minx_orig, maxx_orig, miny_orig, maxy_orig
    else:
        fig_w, fig_h = PAPER_SIZES_IN.get(paper_format, PAPER_SIZES_IN["A4 (Landscape)"])
        map_w = in2m(fig_w, scale)
        map_h = in2m(fig_h, scale)
        cx = (minx_orig + maxx_orig) / 2
        cy = (miny_orig + maxy_orig) / 2
        minx, maxx = cx - map_w / 2, cx + map_w / 2
        miny, maxy = cy - map_h / 2, cy + map_h / 2

    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.set_xlim(minx, maxx)
    ax.set_ylim(miny, maxy)
    ax.set_aspect("equal")
    ax.axis("off")

    return fig, ax, (minx, maxx, miny, maxy)


# ---------------------------------------------------------------------------
# Magnetic north lines
# ---------------------------------------------------------------------------

def add_magnetic_north_lines(ax, extent, scale, rotation=0.0, spacing_mm=30,
                              zorder=20, sym_library=None, current_crs="EPSG:5514"):
    spacing_m = (spacing_mm / 1000.0) * scale
    minx, maxx, miny, maxy = extent
    cx = (minx + maxx) / 2
    cy = (miny + maxy) / 2
    diag = np.hypot(maxx - minx, maxy - miny)
    n = int(diag / spacing_m) + 2

    lines = []
    for i in range(-n, n + 1):
        x = cx + i * spacing_m
        line = LineString([(x, cy - diag), (x, cy + diag)])
        if rotation != 0:
            line = affinity.rotate(line, -rotation, origin=(cx, cy))
        lines.append(line)

    map_box = box(minx, miny, maxx, maxy)
    clipped = MultiLineString(lines).intersection(map_box)
    if clipped.is_empty:
        return
    visible = list(clipped.geoms) if hasattr(clipped, "geoms") else [clipped]
    gdf = gpd.GeoDataFrame(geometry=visible)

    if sym_library and sym_library.has("sym601"):
        plot_symbol(ax, "sym601", gdf, zorder, sym_library, current_crs, scale=scale)
    else:
        gdf.plot(ax=ax, color="#21d1ff", linewidth=0.35, zorder=zorder)


# ---------------------------------------------------------------------------
# Main render function
# ---------------------------------------------------------------------------

def _plot_symbol_rotated(ax, sym_key, gdf, zorder, sym_library, current_crs, rotate_deg=0,
                          scale: float = 10_000):
    """Vykreslí bodový symbol s rotací — používá se pro prohlubně (180°)."""
    from .symbols import _strip_custom_keys
    from matplotlib.patches import PathPatch
    from matplotlib.transforms import Affine2D

    sym_data = sym_library.get(sym_key) if sym_library else None
    if sym_data is None or sym_data.get("type") != "point" or sym_data.get("path") is None:
        plot_symbol(ax, sym_key, gdf, zorder, sym_library, current_crs, scale=scale)
        return

    sym_path = sym_data["path"]
    sym_props = sym_data["props"].copy()
    _strip_custom_keys(sym_props)
    if "solid_capstyle" in sym_props:
        sym_props["capstyle"] = sym_props.pop("solid_capstyle")

    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        pts = []
        if geom.geom_type == "Point":
            pts.append((geom.x, geom.y))
        elif geom.geom_type == "MultiPoint":
            pts.extend([(p.x, p.y) for p in geom.geoms])
        for x, y in pts:
            t = Affine2D().rotate_deg(rotate_deg).translate(x, y) + ax.transData
            patch = PathPatch(sym_path, transform=t, zorder=zorder, **sym_props)
            ax.add_patch(patch)


def render_map(
    *,
    grid_x, grid_y,
    dmr_grid_cubic,
    dmr_grid_linear,
    gdf_vegetation,
    gdf_rocks,
    contour_layers,
    depressions,
    knolls,
    pits=None,
    gullies=None,
    gdf_osm,
    zabaged_gdfs,
    isom_gdfs,
    extent,
    clip_polygon,
    sym_library,
    current_crs,
    scale,
    paper_format,
    north_rotation,
    layer_visibility,
    output_png_path,
    progress_cb=None,
    collector=None,
    selected_codes: set | None = None,
    gdf_ortho=None,
    slope_lines=None,
    gdf_undergrowth=None,
) -> dict:
    """
    Sestaví matplotlib mapu a uloží ji jako PNG + world file.
    Vrátí { png_path, world_file_path }.
    """
    from .vector_layers import add_vector_layers

    def _cb(msg):
        if progress_cb:
            progress_cb(msg)

    _cb("Sestavuji mapu...")

    fig, ax, map_extent = setup_map_figure(extent, paper_format, scale)
    map_minx, map_maxx, map_miny, map_maxy = map_extent
    clip_box_map = box(map_minx, map_miny, map_maxx, map_maxy)

    # Dummy gridy pro add_vector_layers pokud nejsou k dispozici (tile mode)
    if grid_x is None or grid_y is None:
        _nx = max(10, int((map_maxx - map_minx) / 50))
        _ny = max(10, int((map_maxy - map_miny) / 50))
        grid_x, grid_y = np.mgrid[map_minx:map_maxx:complex(0, _nx),
                                    map_miny:map_maxy:complex(0, _ny)]
    if dmr_grid_linear is None:
        dmr_grid_linear = np.zeros_like(grid_x)
    if dmr_grid_cubic is None:
        dmr_grid_cubic = np.zeros_like(grid_x)

    # Magnetický sever
    if layer_visibility.get("magnetic_lines", False):
        add_magnetic_north_lines(ax, map_extent, scale, rotation=north_rotation,
                                  spacing_mm=30, zorder=50,
                                  sym_library=sym_library, current_crs=current_crs)

    # Clip path
    if clip_polygon:
        try:
            clip_patch = MplPolygon(
                np.array(clip_polygon.exterior.coords),
                transform=ax.transData,
            )
            ax.set_clip_path(clip_patch)
        except Exception:
            pass

    # Vegetace
    if layer_visibility.get("vegetation", True) and gdf_vegetation is not None and not gdf_vegetation.empty:
        _cb("Kreslím vegetaci...")
        VEG_MAP = {
            "Paseka": "sym403", "Louka": "sym401",
            "Les": "sym405", "Vysoky_porost": "sym406",
            "Stredni_porost": "sym408", "Nizky_porost": "sym410",
        }
        try:
            veg_clipped = gpd.clip(gdf_vegetation, clip_box_map)
            for class_name, sym_key in VEG_MAP.items():
                code = _oom_isom_code(sym_key)
                if selected_codes is not None and code not in selected_codes:
                    continue
                if class_name in veg_clipped.get("class_name", pd.Series()).values:
                    mask = veg_clipped["class_name"] == class_name
                    sub = veg_clipped[mask]
                    if not sub.empty:
                        plot_symbol(ax, sym_key, sub, 1.0 + list(VEG_MAP).index(class_name) * 0.1,
                                    sym_library, current_crs, scale=scale)
        except Exception as e:
            print(f"[renderer] Chyba vegetace: {e}")

    # Ortofoto (jen 1:4000, volitelné): zeleň 401 nad LiDAR otevřeným
    # prostorem (1.0/1.1), ale pod lesem (1.2+), aby koruny stromů zůstaly.
    # Zpevněná plocha 501 nad vší LiDAR vegetací (1.0–1.5) — auta a
    # pouliční mobiliář jinak v nDSM vypadají jako nízký porost. Je i nad
    # 520 (1.5): OSM fallback 520 bere celé landuse=residential/industrial,
    # takže by jinak ve městě zakryl všechno; zelené zahrady pod 520 zůstanou.
    if gdf_ortho is not None and not gdf_ortho.empty:
        _cb("Kreslím zpevněné plochy a zeleň z ortofota...")
        try:
            ortho_cl = gpd.clip(gdf_ortho, clip_box_map)
            for class_name, sym_key, zo, vis_key in [
                ("Orto_zelen", "sym401", 1.15, "vegetation"),
                ("Orto_zpevneno", "sym501", 1.55, "roads"),
            ]:
                if not layer_visibility.get(vis_key, True):
                    continue
                if selected_codes is not None and _oom_isom_code(sym_key) not in selected_codes:
                    continue
                sub = ortho_cl[ortho_cl["class_name"] == class_name]
                if not sub.empty:
                    plot_symbol(ax, sym_key, sub, zo, sym_library, current_crs, scale=scale)
        except Exception as e:
            print(f"[renderer] Chyba ortofoto ploch: {e}")

    # Podrost (šrafy 407/409) — nad plochami vegetace, pod vším ostatním
    if (layer_visibility.get("vegetation", True) and gdf_undergrowth is not None
            and not gdf_undergrowth.empty):
        _cb("Kreslím podrost...")
        try:
            ug_cl = gpd.clip(gdf_undergrowth, clip_box_map)
            for class_name, sym_key, zo in [("Podrost_pomaly", "sym407", 1.7),
                                             ("Podrost_chuze", "sym409", 1.71)]:
                if selected_codes is not None and _oom_isom_code(sym_key) not in selected_codes:
                    continue
                sub = ug_cl[ug_cl["class_name"] == class_name]
                if not sub.empty:
                    plot_symbol(ax, sym_key, sub, zo, sym_library, current_crs, scale=scale)
        except Exception as e:
            print(f"[renderer] Chyba podrostu: {e}")

    # Skály
    if layer_visibility.get("rocks", True):
        if gdf_rocks is not None and not gdf_rocks.empty and (selected_codes is None or "201" in selected_codes):
            _cb("Kreslím skály...")
            try:
                rocks_cl = gpd.clip(gdf_rocks, clip_box_map)
                if not rocks_cl.empty:
                    rocks_cl.plot(ax=ax, color="black", zorder=51)
            except Exception as e:
                print(f"[renderer] Chyba skal: {e}")

    # Vrstevnice — vlastní přepínač "contours", nezávislý na "rocks"
    # (dřív byly omylem zanořené pod skalami, takže vypnutí skal
    # v Layer Selectoru zhaslo i všechny vrstevnice)
    if layer_visibility.get("contours", True):
        _cb("Kreslím vrstevnice...")
        for sym_key, layer_key, zo in [
            ("sym101", "base", 50),
            ("sym102", "major", 50),
            ("sym103", "minor", 50),
        ]:
            if selected_codes is not None and _oom_isom_code(sym_key) not in selected_codes:
                continue
            gdf_c = contour_layers.get(layer_key)
            if gdf_c is not None and not gdf_c.empty:
                plot_symbol(ax, sym_key, gdf_c, zo, sym_library, current_crs, scale=scale)

        # Spádovky (jámy) — stejná barva a tloušťka jako vrstevnice, ke které patří
        if slope_lines is not None and not slope_lines.empty:
            for sym_key, layers in [("sym101", ("base", "major")), ("sym103", ("minor",))]:
                if selected_codes is not None and _oom_isom_code(sym_key) not in selected_codes:
                    continue
                sub = slope_lines[slope_lines["layer"].isin(layers)]
                if not sub.empty:
                    plot_symbol(ax, sym_key, sub, 50, sym_library, current_crs, scale=scale)

    # Terénní mikrotvary
    if layer_visibility.get("contours", True):
        if depressions and (selected_codes is None or "111" in selected_codes):
            _cb("Kreslím prohlubně...")
            dep_gdf = gpd.GeoDataFrame(geometry=depressions, crs=current_crs)
            # Prohlubně (sym111) se kreslí otočené o 180° — stejně jako v originálu
            _plot_symbol_rotated(ax, "sym111", dep_gdf, 21, sym_library, current_crs, rotate_deg=180,
                                 scale=scale)
        if knolls and (selected_codes is None or "109" in selected_codes):
            _cb("Kreslím kupky...")
            kno_gdf = gpd.GeoDataFrame(geometry=knolls, crs=current_crs)
            plot_symbol(ax, "sym109", kno_gdf, 21, sym_library, current_crs, scale=scale)
        for sym_key, geoms in (("sym112", pits), ("sym107", gullies)):
            if geoms and (selected_codes is None or _oom_isom_code(sym_key) in selected_codes):
                plot_symbol(ax, sym_key, gpd.GeoDataFrame(geometry=geoms, crs=current_crs), 21,
                            sym_library, current_crs, scale=scale)

    # Vektorové vrstvy (OSM + ZABAGED + ISOM)
    # Volá se vždy — add_vector_layers si poradí s prázdným gdf_osm,
    # ZABAGED a ISOM data se zpracují i bez OSM.
    _cb("Kreslím OSM a ZABAGED® data...")
    add_vector_layers(
        ax=ax,
        gdf=gdf_osm,
        extent=map_extent,
        zabaged_gdfs=zabaged_gdfs,
        dmr_grid=dmr_grid_linear,
        grid_x=grid_x,
        grid_y=grid_y,
        visibility=layer_visibility,
        isom_gdfs=isom_gdfs,
        sym_library=sym_library,
        current_crs=current_crs,
        collector=collector,
        selected_codes=selected_codes,
        scale=scale,
    )

    # Uložení PNG
    # Bez bbox_inches="tight": osy vyplňují celou figuru (subplots_adjust 0..1,
    # axis off, artisti oříznutí na osy), takže výřez je stejný — ale "tight"
    # nutil matplotlib vykreslit celou mapu DVAKRÁT (jednou jen kvůli změření).
    _cb(f"Ukládám PNG ({PNG_DPI} DPI)...")
    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    transparent = paper_format == "Data Extent"
    plt.savefig(output_png_path, dpi=PNG_DPI, transparent=transparent)
    plt.close(fig)

    # Malý náhled pro web — prohlížeč nemusí kvůli miniatuře stahovat celé PNG
    preview_path = os.path.splitext(output_png_path)[0] + "_preview.png"
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None  # vlastní výstup, ne cizí vstup
        with Image.open(output_png_path) as img:
            img.thumbnail((PREVIEW_MAX_PX, PREVIEW_MAX_PX), Image.LANCZOS)
            img.save(preview_path, optimize=True)
    except Exception as e:
        print(f"[renderer] Náhled PNG chyba: {e}")
        preview_path = None

    # World file
    world_file_path = os.path.splitext(output_png_path)[0] + ".pgw"
    try:
        from PIL import Image
        with Image.open(output_png_path) as img:
            img_w, img_h = img.width, img.height
        psx = (map_maxx - map_minx) / img_w
        psy = (map_maxy - map_miny) / img_h
        content = f"{psx}\n0.0\n0.0\n{-psy}\n{map_minx + psx/2}\n{map_maxy - psy/2}\n"
        with open(world_file_path, "w") as f:
            f.write(content)
    except Exception as e:
        print(f"[renderer] World file error: {e}")
        world_file_path = None

    _cb("Mapa uložena.")
    return {"png_path": output_png_path, "world_file_path": world_file_path,
            "preview_path": preview_path}
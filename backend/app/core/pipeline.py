"""
pipeline.py — tile-based orchestrace analýzy.

Oblast se rozdělí na dlaždice max TILE_SIZE_M × TILE_SIZE_M s překryvem OVERLAP_M.
Každá dlaždice se zpracuje samostatně (DTM, DSM, vegetace, skály, vrstevnice).
Výsledky se sloučí do finálního PNG a GPKG.
"""
import os
import gc
import gzip
import time
import math
import pickle
import tempfile
import numpy as np
import rasterio
import rasterio.transform
import rasterio.features
import rasterio.merge
import geopandas as gpd
import osmnx as ox
import fiona
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
from pyproj import CRS, Transformer
from shapely.geometry import box
from rasterio.features import rasterize
from rasterio.io import MemoryFile
from .memory_utils import release_memory   # uprav cestu podle skutečné struktury (např. z app.core.memory_utils)
from .processor import (
    load_dmp_grid,
    split_points_to_tiles, read_tile_points,
    dtm_grids_from_points, vegetation_height_grid,
    classify_vegetation, vectorize_rocks,
    make_clip_polygon,
)
from .laz_thin import cell_size
from .microrelief import detect as detect_microrelief
from .renderer import generate_contour_layers, prune_contours, setup_map_figure, find_slope_lines
from .symbols import SymbolLibrary
from .exporter import OomCollector
from .geo_ref import horizontal_crs, crs_label, crs_for_oom, magnetic_north_rotation, isom_scale
from .zabaged_wfs import download_zabaged_wfs
from .ortho_surface import fetch_ortho, ortho_surface_gdf

# Max velikost dlaždice v metrech. 1500×1500 m (+ překryv) při 0.5m pixelu ≈ 13M pixelů,
# špička paměti jedné dlaždice ~1,5–2 GB (měřeno; dominuje Delaunayova triangulace).
TILE_SIZE_M = 1500
OVERLAP_M = 150   # překryv kvůli artefaktům na hranicích
UNDERGROWTH_SYM = {"Podrost_pomaly": "sym407", "Podrost_chuze": "sym409"}
DSM_MARGIN_M = 5  # DSM body i kousek za hranou dlaždice, ať lineární interpolace nemá díry u okraje


def _cache_path(output_dir, job_id):
    return os.path.join(output_dir, f"{job_id}_vectorcache.pkl")


def render_from_cache(job_id: str, output_dir: str, selected_codes=None,
                       layer_visibility: dict | None = None,
                       progress_cb=None) -> dict:
    """
    Znovu vyrenderuje PNG z už spočtených vektorových dat (bez opětovného
    zpracování LiDAR dlaždic a bez nového stažení OSM/ZABAGED). Používá se
    pro export s jiným výběrem vrstev poté, co uživatel proklikal live náhled.
    GPKG se v tomto kroku znovu negeneruje — ten vzniká jen u plného run_pipeline.
    """
    from .renderer import render_map

    cache_path = _cache_path(output_dir, job_id)
    with gzip.open(cache_path, "rb") as f:
        cache = pickle.load(f)

    sym_library = SymbolLibrary(cache["sym_xml"])

    def cb(msg):
        if progress_cb:
            progress_cb(msg)

    output_png = os.path.join(output_dir, f"{job_id}_OMap_custom.png")
    result = render_map(
        grid_x=None, grid_y=None,
        dmr_grid_cubic=None, dmr_grid_linear=None,
        gdf_vegetation=cache["merged"]["gdf_vegetation"],
        gdf_rocks=cache["merged"]["gdf_rocks"],
        contour_layers=cache["merged"]["contour_layers"],
        slope_lines=cache["merged"].get("slope_lines"),
        gdf_undergrowth=cache["merged"].get("gdf_undergrowth"),
        depressions=cache["merged"]["depressions"],
        knolls=cache["merged"]["knolls"],
        pits=cache["merged"].get("pits"),
        gullies=cache["merged"].get("gullies"),
        gdf_ortho=cache["merged"].get("gdf_ortho"),
        gdf_osm=cache["gdf_osm"],
        zabaged_gdfs=cache["zabaged_gdfs"],
        isom_gdfs=cache["isom_gdfs"],
        extent=cache["global_extent"],
        clip_polygon=cache["merged"]["clip_polygon"],
        sym_library=sym_library,
        current_crs=cache["current_crs"],
        scale=cache["scale"],
        paper_format=cache["paper_format"],
        north_rotation=cache["north_rotation"],
        layer_visibility=layer_visibility or cache["layer_visibility"],
        output_png_path=output_png,
        progress_cb=cb,
        collector=None,
        selected_codes=set(selected_codes) if selected_codes else None,
    )
    return {"png_path": result["png_path"], "world_file_path": result.get("world_file_path")}


def _microrelief_avoid(gdf_osm):
    """Okolí cest, vody a budov: násep, břeh ani výkop u domu není kupka či rýha."""
    if gdf_osm is None or gdf_osm.empty:
        return None
    from shapely.ops import unary_union
    parts = []
    for col, dist in (("highway", 8), ("railway", 10), ("waterway", 15), ("building", 8)):
        if col in gdf_osm.columns:
            parts += [g.buffer(dist) for g in gdf_osm.loc[gdf_osm[col].notna(), "geometry"]
                      if g is not None and not g.is_empty]
    if "natural" in gdf_osm.columns:
        parts += [g.buffer(8) for g in gdf_osm.loc[gdf_osm["natural"] == "water", "geometry"]
                  if g is not None and not g.is_empty]
    return unary_union(parts) if parts else None


def _compute_tiles(minx, maxx, miny, maxy, tile_size, overlap):
    """Vrátí seznam (tx0, tx1, ty0, ty1) dlaždic s překryvem."""
    tiles = []
    x = minx
    while x < maxx:
        x1 = min(x + tile_size, maxx)
        y = miny
        while y < maxy:
            y1 = min(y + tile_size, maxy)
            # S překryvem
            tx0 = max(minx, x - overlap)
            tx1 = min(maxx, x1 + overlap)
            ty0 = max(miny, y - overlap)
            ty1 = min(maxy, y1 + overlap)
            tiles.append((tx0, tx1, ty0, ty1, x, x1, y, y1))
            y = y1
        x = x1
    return tiles


def _process_tile(
    tile_bbox, dtm_tile_file, dsm_tile_file, dmp_path, params, sym_library,
    get_osm, zabaged_gdfs, isom_gdfs,
    tile_idx, total_tiles, cb,
):
    """
    Zpracuje jednu dlaždici. Vrátí dict s GeoDataFrames a numpy gridy.
    tx0,tx1,ty0,ty1 = bbox s překryvem (zpracovává se)
    core_x0,x1,y0,y1 = core bbox bez překryvu (vystřihuje se)
    """
    tx0, tx1, ty0, ty1, core_x0, core_x1, core_y0, core_y1 = tile_bbox
    pct_base = int(12 + (tile_idx / total_tiles) * 68)

    CURRENT_CRS = params["crs"]
    SIGMA = params["sigma"]
    SLOPE_THRESHOLD = params["slope_threshold"]
    BINS = params["bins"]
    CONTOUR_INTERVAL = params.get("contour_interval", 5)
    DEP = params.get("depressions", {})
    KNO = params.get("knolls", {})
    FIXED_PIXEL_SIZE = 0.5

    def tcb(msg):
        cb(pct_base, f"Dlaždice {tile_idx+1}/{total_tiles}: {msg}")

    # DTM — body dlaždice už jsou předpřipravené z jednoho průchodu LAZ
    # (split_points_to_tiles).
    tcb("Interpoluji DTM...")
    try:
        dmr_grid_cubic, dmr_grid_linear, grid_x, grid_y, extent, dmr_points, dmr_z = dtm_grids_from_points(
            read_tile_points(dtm_tile_file),
            pixel_size=FIXED_PIXEL_SIZE,
            sigma_smooth=SIGMA,
            cell=params["dtm_cell"],
            progress_cb=tcb,
        )
    except Exception as e:
        print(f"[tile {tile_idx}] DTM chyba: {e}")
        return None
    finally:
        _remove_quiet(dtm_tile_file)

    minx, maxx, miny, maxy = extent
    shape = grid_x.shape
    transform = rasterio.transform.from_bounds(minx, miny, maxx, maxy,
                                                width=shape[0], height=shape[1])
    clip_polygon = make_clip_polygon(dmr_points)
    del dmr_z

    # Výška porostu v hrubší mřížce (viz vegetation_height_grid)
    tcb("Počítám výšku porostu...")
    SCALE = params.get("scale", 10_000)
    veg_kw = dict(extent=extent, pixel_size=FIXED_PIXEL_SIZE, cell=params["dsm_cell"], scale=SCALE)
    try:
        if dsm_tile_file:
            vegetation_height, veg_transform = vegetation_height_grid(
                dmr_grid_linear, dsm_points=read_tile_points(dsm_tile_file), **veg_kw)
        elif dmp_path:
            dmp_grid = load_dmp_grid(dmp_path, grid_x, grid_y, extent, CURRENT_CRS)
            vegetation_height, veg_transform = vegetation_height_grid(
                dmr_grid_linear, dmp_grid=dmp_grid, **veg_kw)
            del dmp_grid
        else:
            raise ValueError("DSM není k dispozici")
    except Exception as e:
        print(f"[tile {tile_idx}] DSM chyba: {e}")
        vegetation_height, veg_transform = vegetation_height_grid(
            dmr_grid_linear, dmp_grid=dmr_grid_linear, **veg_kw)
    finally:
        _remove_quiet(dsm_tile_file)

    # Lesní maska z OSM — OSM se stahuje ve vlákně; čeká se na něj až tady
    # (u první dlaždice je obvykle dávno hotové, interpolace trvá déle).
    gdf_osm = get_osm() if callable(get_osm) else get_osm
    veg_shape = vegetation_height.shape
    forest_mask = np.zeros(veg_shape, dtype=np.uint8)
    avoid = None
    if gdf_osm is not None and not gdf_osm.empty:
        try:
            tile_box = box(minx, miny, maxx, maxy)
            gdf_tile_osm = gpd.clip(gdf_osm, tile_box)
            avoid = _microrelief_avoid(gdf_tile_osm)
            natural_col = gdf_tile_osm["natural"].fillna("") if "natural" in gdf_tile_osm.columns else ""
            landuse_col = gdf_tile_osm["landuse"].fillna("") if "landuse" in gdf_tile_osm.columns else ""
            forest_polys = gdf_tile_osm[(natural_col == "wood") | (landuse_col == "forest")].geometry
            if not forest_polys.empty:
                fm_t = rasterize(forest_polys, out_shape=(veg_shape[1], veg_shape[0]),
                                  transform=veg_transform, fill=0, default_value=1, dtype=np.uint8)
                forest_mask = np.flipud(fm_t).T
        except Exception:
            pass

    b1 = BINS[0]
    is_clearing = ((vegetation_height < b1) & (vegetation_height >= 0)) & (forest_mask == 1)
    vegetation_height[is_clearing] = -1

    # Clip maska
    if clip_polygon is not None:
        try:
            cm_t = rasterize([(clip_polygon, 1)], out_shape=(shape[1], shape[0]),
                              transform=transform, fill=0, default_value=1, dtype=np.uint8)
            clip_mask = np.flipud(cm_t).T.astype(bool)
            dmr_grid_linear_viz = np.nan_to_num(dmr_grid_linear, nan=0)
            dmr_grid_linear_viz[~clip_mask] = 0
            dmr_grid_cubic_viz = np.nan_to_num(dmr_grid_cubic, nan=0)
            dmr_grid_cubic_viz[~clip_mask] = np.nan
            print(f"[debug-contours] clip_polygon.bounds={clip_polygon.bounds}, "
                  f"clip_mask shape={clip_mask.shape}, pixelů uvnitř={int(np.sum(clip_mask))}/{clip_mask.size}, "
                  f"grid extent=({grid_x.min():.0f}..{grid_x.max():.0f}, {grid_y.min():.0f}..{grid_y.max():.0f})")
        except Exception as e:
            print(f"[debug-contours] Clip maska selhala: {e}")
            dmr_grid_linear_viz = np.nan_to_num(dmr_grid_linear, nan=0)
            dmr_grid_cubic_viz = np.nan_to_num(dmr_grid_cubic, nan=0)
    else:
        print("[debug-contours] clip_polygon is None — bez ořezu")
        dmr_grid_linear_viz = np.nan_to_num(dmr_grid_linear, nan=0)
        dmr_grid_cubic_viz = np.nan_to_num(dmr_grid_cubic, nan=0)

    del dmr_grid_linear, dmr_grid_cubic
    gc.collect()

    # Vegetace, skály, vrstevnice, mikrotvary
    tcb("Klasifikuji vegetaci...")
    gdf_vegetation = classify_vegetation(vegetation_height, BINS, veg_transform, isom_scale(SCALE))
    if gdf_vegetation is not None and not gdf_vegetation.empty:
        gdf_vegetation = gdf_vegetation.set_crs(CURRENT_CRS, allow_override=True)
    print(f"[debug-contours] gdf_vegetation před clip_to_core: "
          f"{0 if gdf_vegetation is None else len(gdf_vegetation)} prvků, "
          f"bounds={None if gdf_vegetation is None or gdf_vegetation.empty else tuple(gdf_vegetation.total_bounds)}")
    del vegetation_height
    gc.collect()

    # Podrost z mračna bodů (jen PL/CH/FR — viz undergrowth.py)
    gdf_undergrowth = None
    if params.get("undergrowth_tif"):
        tcb("Podrost...")
        try:
            from .undergrowth import undergrowth_polygons
            ug = undergrowth_polygons(params["undergrowth_tif"], (minx, miny, maxx, maxy),
                                      scale=params.get("scale", 10_000))
            if ug:
                gdf_undergrowth = gpd.GeoDataFrame(
                    {"class_name": [c for _, c in ug]}, geometry=[g for g, _ in ug], crs=CURRENT_CRS)
            print(f"[tile {tile_idx}] Podrost: {len(ug)} ploch")
        except Exception as e:
            print(f"[tile {tile_idx}] Podrost chyba: {e}")

    tcb("Vektorizuji skály...")
    gdf_rocks = vectorize_rocks(grid_x, grid_y, dmr_grid_linear_viz, transform,
                                  slope_threshold_deg=SLOPE_THRESHOLD)
    if gdf_rocks is not None and not gdf_rocks.empty:
        gdf_rocks = gdf_rocks.set_crs(CURRENT_CRS, allow_override=True)

    tcb("Generuji vrstevnice...")
    contour_layers = generate_contour_layers(grid_x, grid_y, dmr_grid_cubic_viz,
                                              clip_polygon=clip_polygon,
                                              interval=CONTOUR_INTERVAL,
                                              scale=isom_scale(SCALE))
    valid_cubic = np.isfinite(dmr_grid_cubic_viz) & (dmr_grid_cubic_viz > 0)
    print(f"[debug-contours] dmr_grid_cubic_viz: platných pixelů={int(np.sum(valid_cubic))}/{dmr_grid_cubic_viz.size}, "
          f"min/max Z={np.nanmin(dmr_grid_cubic_viz) if np.any(valid_cubic) else 'N/A'}"
          f"/{np.nanmax(dmr_grid_cubic_viz) if np.any(valid_cubic) else 'N/A'}")
    print(f"[debug-contours] contour_layers PŘED clip_to_core: " +
          ", ".join(f"{k}={0 if v is None else len(v)}" for k, v in contour_layers.items()))
    for k, gdf_c in contour_layers.items():
        if not gdf_c.empty:
            contour_layers[k] = gdf_c.set_crs(CURRENT_CRS, allow_override=True)

    # Generalizace dřív než spádovky a ořez na core (tady jsou čáry ještě celé)
    contour_layers = prune_contours(contour_layers, extent, isom_scale(SCALE))

    # Spádovky ve velkých jámách — z vrstevnic celé dlaždice i s překryvem
    # (jáma u hranice dlaždice je tu ještě celá a uzavřená); do výsledku jen
    # čárky začínající v core, ať se mezi dlaždicemi neduplikují.
    try:
        gdf_slope = find_slope_lines(
            contour_layers, grid_x, grid_y, dmr_grid_cubic_viz,
            scale=params.get("scale", 10_000),
            min_diameter_m=params.get("dep_max_diameter", 5),
        )
    except Exception as e:
        print(f"[tile {tile_idx}] Spádovky chyba: {e}")
        gdf_slope = gpd.GeoDataFrame({"layer": []}, geometry=[])
    del dmr_grid_cubic_viz, valid_cubic

    tcb("Kupky, jámy a rýhy...")
    try:
        forms = detect_microrelief(
            np.where(dmr_grid_linear_viz > 0, dmr_grid_linear_viz, np.nan),
            float(grid_x[0, 0]), float(grid_y[0, 0]), FIXED_PIXEL_SIZE,
            knoll=(params["kno_min_height"], params["kno_min_diameter"], params["kno_max_diameter"]),
            depression=(params["dep_min_depth"], params["dep_min_diameter"], params["dep_max_diameter"]),
            avoid=avoid)
    except Exception as e:
        print(f"[tile {tile_idx}] Malé tvary chyba: {e}")
        forms = {"knolls": [], "depressions": [], "pits": [], "gullies": []}
    if SCALE <= 5_000:
        forms["gullies"] = []   # ve městě jsou to výkopy a zářezy, ne erozní rýhy

    # Ořez na core bbox (bez překryvu) — aby se prvky neduplikovaly
    core_box = box(core_x0, core_y0, core_x1, core_y1)

    def clip_to_core(gdf):
        if gdf is None or gdf.empty:
            return gdf
        try:
            return gpd.clip(gdf, core_box)
        except Exception:
            return gdf

    gdf_vegetation = clip_to_core(gdf_vegetation)
    gdf_undergrowth = clip_to_core(gdf_undergrowth)
    gdf_rocks = clip_to_core(gdf_rocks)
    for k in contour_layers:
        contour_layers[k] = clip_to_core(contour_layers[k])
    print(f"[debug-contours] core_box.bounds={core_box.bounds}")
    print(f"[debug-contours] contour_layers PO clip_to_core: " +
          ", ".join(f"{k}={0 if v is None else len(v)}" for k, v in contour_layers.items()))
    print(f"[debug-contours] gdf_vegetation po clip_to_core: "
          f"{0 if gdf_vegetation is None else len(gdf_vegetation)} prvků")
    print(f"[debug-contours] gdf_rocks po clip_to_core: "
          f"{0 if gdf_rocks is None else len(gdf_rocks)} prvků")
    if not gdf_slope.empty:
        starts = gpd.points_from_xy(
            [g.coords[0][0] for g in gdf_slope.geometry],
            [g.coords[0][1] for g in gdf_slope.geometry])
        gdf_slope = gdf_slope[[core_box.covers(p) for p in starts]]
    gdf_slope = gdf_slope.set_crs(CURRENT_CRS, allow_override=True)
    print(f"[tile {tile_idx}] Spádovky: {len(gdf_slope)} čárek")
    for k, geoms in forms.items():
        if geoms:
            clipped = clip_to_core(gpd.GeoDataFrame(geometry=geoms, crs=CURRENT_CRS))
            forms[k] = list(clipped.explode(index_parts=False).geometry)
    print(f"[tile {tile_idx}] Malé tvary: " + ", ".join(f"{k}={len(v)}" for k, v in forms.items()))

    del dmr_grid_linear_viz, grid_x, grid_y
    gc.collect()

    return {
        "extent": (core_x0, core_x1, core_y0, core_y1),
        "full_extent": extent,
        "gdf_vegetation": gdf_vegetation,
        "gdf_undergrowth": gdf_undergrowth,
        "gdf_rocks": gdf_rocks,
        "contour_layers": contour_layers,
        "slope_lines": gdf_slope,
        **forms,
        "clip_polygon": clip_polygon,
    }


def _remove_quiet(path):
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


def _merge_tile_results(tile_results):
    """Sloučí výsledky všech dlaždic do jednoho setu GeoDataFrames."""
    all_veg, all_rocks = [], []
    all_contours = {"base": [], "major": [], "minor": []}
    all_forms = {"knolls": [], "depressions": [], "pits": [], "gullies": []}
    all_slope = []
    all_under = []
    all_clips = []

    for tr in tile_results:
        if tr is None:
            continue
        if tr["gdf_vegetation"] is not None and not tr["gdf_vegetation"].empty:
            all_veg.append(tr["gdf_vegetation"])
        if tr["gdf_rocks"] is not None and not tr["gdf_rocks"].empty:
            all_rocks.append(tr["gdf_rocks"])
        for k in all_contours:
            gdf_c = tr["contour_layers"].get(k)
            if gdf_c is not None and not gdf_c.empty:
                all_contours[k].append(gdf_c)
        for k in all_forms:
            all_forms[k].extend(tr[k])
        gs = tr.get("slope_lines")
        if gs is not None and not gs.empty:
            all_slope.append(gs)
        gu = tr.get("gdf_undergrowth")
        if gu is not None and not gu.empty:
            all_under.append(gu)
        if tr["clip_polygon"] is not None:
            all_clips.append(tr["clip_polygon"])

    import pandas as pd
    from shapely.ops import unary_union

    def safe_concat(frames):
        if not frames:
            return gpd.GeoDataFrame()
        return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=frames[0].crs)

    merged_contours = {}
    for k, frames in all_contours.items():
        merged_contours[k] = safe_concat(frames)

    clip_union = unary_union(all_clips) if all_clips else None

    return {
        "gdf_vegetation": safe_concat(all_veg),
        "gdf_rocks": safe_concat(all_rocks),
        "contour_layers": merged_contours,
        "slope_lines": safe_concat(all_slope),
        "gdf_undergrowth": safe_concat(all_under),
        **all_forms,
        "clip_polygon": clip_union,
    }


def run_pipeline(job_id: str, params: dict, file_paths: dict,
                 output_dir: str, progress_cb) -> dict:
    start = time.time()

    # Progress nesmí couvat — zprávy ze stahovacího vlákna (OSM/ZABAGED)
    # přicházejí s nižším % než hlavní výpočet, který mezitím běží dál.
    import threading
    _pct_state = {"pct": 0}
    _pct_lock = threading.Lock()

    def cb(pct, msg):
        with _pct_lock:
            _pct_state["pct"] = max(_pct_state["pct"], int(pct))
            pct = _pct_state["pct"]
            print(f"[pipeline {job_id}] {pct}% — {msg}")
            progress_cb(pct, msg)

    cb(1, "Spouštím analýzu...")

    CURRENT_CRS = params.get("crs", "EPSG:5514")
    SCALE = int(params.get("scale", 10000))
    PAPER_FORMAT = params.get("paper_format", "A4 (Landscape)")
    SIGMA = float(params.get("sigma", 4))
    SLOPE_THRESHOLD = float(params.get("slope_threshold", 45.0))
    # Jen záložní hodnota — normálně se odklon mag. poledníků počítá z polohy
    # mapy (WMM deklinace + sbíhavost poledníků CRS), viz níže
    NORTH_ROTATION = float(params.get("north_rotation", 0.0))
    CONTOUR_INTERVAL = float(params.get("contour_interval", 5))
    BINS = [float(b) for b in params.get("bins", [1, 2, 8, 14])]
    LAYER_VISIBILITY = params.get("layers", {
        "contours": True, "rocks": True, "water": True,
        "vegetation": True, "roads": True, "buildings": True,
        "man_made": True, "magnetic_lines": False,
    })
    # Zpevněné plochy / zeleň z ortofota — jen sprintový klíč 1:4000
    ORTHO_SURFACE = bool(params.get("ortho_surface", False)) and SCALE == 4000
    if SCALE == 4000 or params.get("ortho_surface"):
        cb(1, f"Ortofoto: ortho_surface={params.get('ortho_surface')!r}, měřítko={SCALE} "
              f"→ {'zapnuto' if ORTHO_SURFACE else 'vypnuto'}")
    _sel = params.get("selected_codes")
    SELECTED_CODES = set(_sel) if _sel else None

    dep_params = params.get("depressions", {})
    DEP_MIN_DIAM = float(dep_params.get("min_diameter", 2))
    DEP_MAX_DIAM = float(dep_params.get("max_diameter", 10))
    DEP_MIN_DEPTH = float(dep_params.get("min_depth", 0.5))

    kno_params = params.get("knolls", {})
    KNO_MIN_DIAM = float(kno_params.get("min_diameter", 1.5))
    KNO_MAX_DIAM = float(kno_params.get("max_diameter", 10))
    KNO_MIN_HEIGHT = float(kno_params.get("min_height", 0.5))

    tile_params = {
        "crs": CURRENT_CRS, "sigma": SIGMA,
        "slope_threshold": SLOPE_THRESHOLD, "bins": BINS,
        "contour_interval": CONTOUR_INTERVAL,
        "dep_min_diameter": DEP_MIN_DIAM, "dep_max_diameter": DEP_MAX_DIAM,
        "dep_min_depth": DEP_MIN_DEPTH,
        "kno_min_diameter": KNO_MIN_DIAM, "kno_max_diameter": KNO_MAX_DIAM,
        "kno_min_height": KNO_MIN_HEIGHT,
        "scale": SCALE,   # délka spádovek, min. plocha podrostu (mm na mapě)
    }

    # Symbols
    if SCALE == 10000:
        sym_xml = "symbols10.xml"
    elif SCALE == 4000:
        sym_xml = "symbols4.xml"
    else:
        sym_xml = "symbols15.xml"
    for candidate in [sym_xml,
                       os.path.join(os.path.dirname(__file__), "..", "..", sym_xml),
                       os.path.join(os.path.dirname(__file__), sym_xml)]:
        if os.path.exists(candidate):
            sym_xml = candidate
            break
    sym_library = SymbolLibrary(sym_xml)

    dmr_path = file_paths["dtm"]
    dmp_path = file_paths.get("dsm", "") or ""
    # Ověř že DSM soubor skutečně existuje — pokud ne, pipeline běží bez vegetace
    if dmp_path and not os.path.exists(dmp_path):
        cb(3, f"Varování: DSM soubor nenalezen ({os.path.basename(dmp_path)}), pokračuji bez vegetace")
        dmp_path = ""

    # Zjisti rozsah dat z LAZ hlavičky
    cb(3, "Zjišťuji rozsah dat...")
    import laspy
    with laspy.open(dmr_path) as fh:
        hdr = fh.header
        try:
            src_crs = hdr.parse_crs() or CRS.from_epsg(5514)
        except Exception:
            src_crs = CRS.from_epsg(5514)
        raw_minx, raw_maxx = float(hdr.x_min), float(hdr.x_max)
        raw_miny, raw_maxy = float(hdr.y_min), float(hdr.y_max)

    # CRS výstupu = vždy CRS dat (hlavička LAZ), uživatel ho nevolí.
    # Bez CRS v hlavičce rozhoduje rozsah souřadnic stejně jako
    # processor._source_crs_of — polské LAZ nemají CRS v headeru:
    # EPSG:5514 (S-JTSK): záporné souřadnice
    # EPSG:2180 (PL-1992): kladné souřadnice ~140k-900k
    src_crs = horizontal_crs(src_crs)
    if src_crs.equals(CRS.from_epsg(5514)) and raw_minx > 0 and raw_miny > 0:
        cb(3, f"Detekován EPSG:2180 (PL) z rozsahu souřadnic ({raw_minx:.0f}, {raw_miny:.0f})")
        src_crs = CRS.from_epsg(2180)
    CURRENT_CRS = crs_label(src_crs)
    tile_params["crs"] = CURRENT_CRS

    # Podrost (407/409) — raster ze stahování (undergrowth.py) leží vedle DMR
    from .undergrowth import UNDERGROWTH_FILENAME
    _ug = os.path.join(os.path.dirname(dmr_path), UNDERGROWTH_FILENAME)
    tile_params["undergrowth_tif"] = _ug if os.path.exists(_ug) else None
    if tile_params["undergrowth_tif"]:
        cb(3, "Podrost: data z mračna bodů k dispozici")
    cb(3, f"Souřadnicový systém z dat: {src_crs.name} ({CURRENT_CRS if CURRENT_CRS.startswith('EPSG:') else 'bez EPSG kódu'})")

    try:
        dst_crs = CRS.from_string(CURRENT_CRS)
        if src_crs != dst_crs:
            t = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
            xs, ys = t.transform([raw_minx, raw_maxx], [raw_miny, raw_maxy])
            global_minx, global_maxx = min(xs), max(xs)
            global_miny, global_maxy = min(ys), max(ys)
        else:
            global_minx, global_maxx = raw_minx, raw_maxx
            global_miny, global_maxy = raw_miny, raw_maxy
    except Exception:
        global_minx, global_maxx = raw_minx, raw_maxx
        global_miny, global_maxy = raw_miny, raw_maxy

    area_km2 = ((global_maxx - global_minx) / 1000) * ((global_maxy - global_miny) / 1000)
    cb(4, f"Oblast: {(global_maxx-global_minx)/1000:.1f} × {(global_maxy-global_miny)/1000:.1f} km (~{area_km2:.1f} km²)")

    # Pokud máme bbox výběru z frontendu, použij ho pro extent
    # LAZ bez ořezu pokrývá celou dlaždici GUGiK, ne jen vybranou oblast
    user_bbox = params.get("bbox")
    if user_bbox and CURRENT_CRS == "EPSG:2180":
        try:
            t_bbox = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)
            xs_b, ys_b = t_bbox.transform(
                [float(user_bbox["min_lon"]), float(user_bbox["max_lon"]),
                 float(user_bbox["min_lon"]), float(user_bbox["max_lon"])],
                [float(user_bbox["min_lat"]), float(user_bbox["min_lat"]),
                 float(user_bbox["max_lat"]), float(user_bbox["max_lat"])]
            )
            global_minx = min(xs_b)
            global_maxx = max(xs_b)
            global_miny = min(ys_b)
            global_maxy = max(ys_b)
            cb(4, f"Extent z uživatelského bbox: E={global_minx:.0f}..{global_maxx:.0f}, N={global_miny:.0f}..{global_maxy:.0f}")
            area_km2 = ((global_maxx - global_minx) / 1000) * ((global_maxy - global_miny) / 1000)
            cb(4, f"Oblast (bbox): {(global_maxx-global_minx)/1000:.1f} × {(global_maxy-global_miny)/1000:.1f} km (~{area_km2:.1f} km²)")
        except Exception as e:
            cb(4, f"Varování: bbox transformace selhala ({e}), použiju LAZ header")

    # Magnetické poledníky: deklinace (WMM) ve středu mapy + úhel zeměpisného
    # severu vůči síti CRS (sbíhavost poledníků) → odklon od severu sítě
    CENTER_LON = CENTER_LAT = None
    try:
        to_wgs_c = Transformer.from_crs(CURRENT_CRS, "EPSG:4326", always_xy=True)
        CENTER_LON, CENTER_LAT = to_wgs_c.transform((global_minx + global_maxx) / 2,
                                                    (global_miny + global_maxy) / 2)
        NORTH_ROTATION, _decl, _tn = magnetic_north_rotation(CURRENT_CRS, CENTER_LON, CENTER_LAT)
        cb(4, f"Mag. deklinace {_decl:+.2f}°, zeměpisný sever vůči síti {_tn:+.2f}° "
              f"→ mag. poledníky {NORTH_ROTATION:+.2f}° od severu sítě")
    except Exception as e:
        cb(4, f"Varování: výpočet mag. deklinace selhal ({e}), poledníky {NORTH_ROTATION:+.1f}°")

    # Výpočet dlaždic
    tiles = _compute_tiles(global_minx, global_maxx, global_miny, global_maxy,
                            TILE_SIZE_M, OVERLAP_M)
    n_tiles = len(tiles)
    cb(5, f"Zpracuji {n_tiles} dlaždic ({TILE_SIZE_M}×{TILE_SIZE_M}m)...")

    # OSM a ZABAGED (REST) se stahují ve vlákně SOUBĚŽNĚ s načítáním LAZ —
    # síťové čekání se tak schová za výpočet místo toho, aby ho blokovalo.
    def _fetch_osm():
        gdf_osm = None
        try:
            # Bez cache — dřív se odpovědi Overpass ukládaly do /tmp/OMapMaker_OSM
            # a nikdo je nemazal (rostlo to s každým jobem navždy).
            ox.settings.use_cache = False
            # osmnx 2.x: názvy jsou http_user_agent / requests_timeout — staré
            # user_agent / timeout se tiše ignorovaly (výchozí UA + 180 s na zrcadlo)
            ox.settings.http_user_agent = "OMapMaker (+https://www.omapmaker.cz)"
            # 90 s — zaseknuté zrcadlo nesmí blokovat job dlouho
            ox.settings.requests_timeout = 90
            # osmnx se před každým dotazem ptá na /api/status kvůli rate limitu;
            # u nedostupného zrcadla tam zbytečně čeká (default až 60 s)
            ox.settings.overpass_rate_limit = False
            to_wgs = Transformer.from_crs(CURRENT_CRS, "EPSG:4326", always_xy=True)
            buf = 300
            mn_lon, mn_lat = to_wgs.transform(global_minx - buf, global_miny - buf)
            mx_lon, mx_lat = to_wgs.transform(global_maxx + buf, global_maxy + buf)
            tags = {
                "highway": True, "building": True, "waterway": True, "natural": True,
                "landuse": True, "leisure": True, "railway": True, "power": True,
                "man_made": True, "barrier": True, "historic": True, "amenity": True,
                "aerialway": True, "water": True, "wetland": True, "military": True,
                "access": True, "bridge": True, "tunnel": True, "surface": True,
                "tracktype": True, "trail_visibility": True, "geological": True,
                "intermittent": True, "covered": True, "place": True, "emergency": True,
                # sprint (sprint_osm.py): plochy vozovek/chodníků bývají jen
                # s area:highway=*, nástupiště jen s public_transport=platform
                "area:highway": True, "public_transport": True,
            }

            # Hlavní instance overpass-api.de u cloudových IP adres (Railway, AWS, ...)
            # občas tvrdě odmítá spojení ("Connection refused") kvůli ochraně proti
            # zahlcení. Zkusíme postupně i veřejná zrcadla, než to celé vzdáme.
            # Pořadí podle spolehlivosti (podzim 2026): z./lz4. jsou přímé
            # instance za overpass-api.de; kumi.systems = private.coffee.
            # overpass.osm.ch (jen data Švýcarska) a overpass.openstreetmap.ru
            # (nefunkční) vyřazeny. Výpadky bývají krátké → dvě kola.
            # z./lz4./overpass-api.de jsou JEDEN cluster — když je "at capacity"
            # (502), padají všechny tři najednou. Proto se střídá s nezávislými
            # servery a mezi koly se čeká (server sám radí exponenciální backoff).
            OVERPASS_MIRRORS = [
                "https://z.overpass-api.de/api",
                "https://overpass.private.coffee/api",
                "https://maps.mail.ru/osm/tools/overpass/api",
                "https://lz4.overpass-api.de/api",
                "https://overpass-api.de/api",
            ]
            OVERPASS_ROUND_PAUSE_S = (0, 20, 60)   # pauza před 1., 2. a 3. kolem
            try:
                from osmnx._errors import InsufficientResponseError
            except Exception:
                InsufficientResponseError = ()
            last_err = None
            attempts = [(r, m) for r in range(len(OVERPASS_ROUND_PAUSE_S)) for m in OVERPASS_MIRRORS]
            for round_i, mirror in attempts:
                if mirror == OVERPASS_MIRRORS[0] and OVERPASS_ROUND_PAUSE_S[round_i]:
                    cb(7, f"OSM: všechna zrcadla přetížená, čekám {OVERPASS_ROUND_PAUSE_S[round_i]} s "
                          f"a zkusím znovu (kolo {round_i + 1}/{len(OVERPASS_ROUND_PAUSE_S)})...")
                    time.sleep(OVERPASS_ROUND_PAUSE_S[round_i])
                ox.settings.overpass_url = mirror
                try:
                    cb(7, f"OSM: zkouším {mirror} ...")
                    gdf_osm = ox.features_from_bbox((mn_lon, mn_lat, mx_lon, mx_lat), tags=tags)
                    cb(8, f"OSM staženo přes {mirror}: {len(gdf_osm)} prvků")
                    last_err = None
                    break
                except InsufficientResponseError as empty_err:
                    # Platná odpověď bez prvků — jiné zrcadlo vrátí totéž.
                    cb(8, f"OSM: v oblasti nejsou žádné prvky ({empty_err})")
                    gdf_osm = None
                    last_err = None
                    break
                except Exception as mirror_err:
                    last_err = mirror_err
                    cb(7, f"OSM: {mirror} selhalo ({type(mirror_err).__name__}: {mirror_err}), "
                          f"zkouším další zrcadlo...")
                    gdf_osm = None
                    continue

            if gdf_osm is None:
                if last_err is None:
                    return None
                raise last_err

            gdf_osm = gdf_osm.to_crs(CURRENT_CRS)
        except Exception as e:
            cb(8, f"Varování OSM: {e}")

        return gdf_osm

    # ZABAGED
    cb(9, "Načítám ZABAGED® soubory...")
    zabaged_gdfs = {}
    target_bbox_geom = box(global_minx, global_miny, global_maxx, global_maxy)

    # Automatické stažení přes ArcGIS REST API — pouze pokud je zaškrtnuto v nastavení
    # a uživatel nenahrál vlastní soubory
    def _fetch_zabaged_rest():
        zabaged_gdfs = {}
        use_zabaged = params.get("download_zabaged", False)
        if use_zabaged and not file_paths.get("zabaged"):
            cb(9, "Stahuji ZABAGED® data z ČÚZK REST API...")
            try:
                to_wgs_zab = Transformer.from_crs(CURRENT_CRS, "EPSG:4326", always_xy=True)
                zab_minx, zab_miny = to_wgs_zab.transform(global_minx, global_miny)
                zab_maxx, zab_maxy = to_wgs_zab.transform(global_maxx, global_maxy)
                zabaged_gdfs = download_zabaged_wfs(
                    bbox_wgs84=(zab_minx, zab_miny, zab_maxx, zab_maxy),
                    target_crs=CURRENT_CRS,
                    progress_cb=lambda msg: cb(9, msg),
                )
                cb(9, f"ZABAGED staženo: {len(zabaged_gdfs)} vrstev")
            except Exception as e:
                cb(9, f"Varování ZABAGED REST: {e}")

        return zabaged_gdfs

    from concurrent.futures import ThreadPoolExecutor
    _net_pool = ThreadPoolExecutor(max_workers=3)
    cb(6, "Stahuji OSM data (souběžně s načítáním LiDARu)...")
    _osm_future = _net_pool.submit(_fetch_osm)
    _zab_future = _net_pool.submit(_fetch_zabaged_rest)
    _ortho_future = None
    if ORTHO_SURFACE:
        cb(6, "Stahuji ortofoto (souběžně s načítáním LiDARu)...")
        _ortho_extent = (global_minx, global_maxx, global_miny, global_maxy)

        def _fetch_ortho_safe():
            try:
                return fetch_ortho(_ortho_extent, CURRENT_CRS, lambda m: cb(9, m))
            except Exception as e:
                cb(9, f"Varování ortofoto: {e} — pokračuji bez zpevněných ploch")
                return None
        _ortho_future = _net_pool.submit(_fetch_ortho_safe)

    # LAZ se čte JEDNOU a body se rozdělí po dlaždicích do dočasných souborů
    # (dřív každá dlaždice dekomprimovala celý soubor znovu).
    tiles_dir = os.path.join(output_dir, "_tiles_tmp")
    tile_boxes = [t[:4] for t in tiles]
    cb(10, "Načítám DTM (jeden průchod pro všechny dlaždice)...")
    tile_params["dtm_cell"] = cell_size("dtm", area_km2)
    tile_params["dsm_cell"] = cell_size("dsm", area_km2)
    dtm_tile_files = split_points_to_tiles(
        dmr_path, CURRENT_CRS, tile_boxes, tiles_dir, kind="dtm", cell=tile_params["dtm_cell"],
        progress_cb=lambda m: cb(10, m))
    dsm_tile_files = [None] * n_tiles
    if dmp_path and os.path.splitext(dmp_path)[1].lower() in (".las", ".laz"):
        cb(11, "Načítám DSM (jeden průchod pro všechny dlaždice)...")
        try:
            dsm_tile_files = split_points_to_tiles(
                dmp_path, CURRENT_CRS, tile_boxes, tiles_dir, kind="dsm",
                margin=DSM_MARGIN_M, cell=tile_params["dsm_cell"], progress_cb=lambda m: cb(11, m))
        except Exception as e:
            cb(11, f"Varování DSM: {e} — pokračuji bez vegetace")
            dsm_tile_files = [None] * n_tiles
            dmp_path = ""

    def _get_osm():
        if not _osm_future.done():
            cb(12, "Čekám na dokončení stahování OSM...")
        return _osm_future.result()

    for path in file_paths.get("zabaged", []):
        fname = os.path.basename(path)
        try:
            # Zjistíme CRS ze souboru — pokud chybí .prj, fallback na EPSG:5514
            try:
                with fiona.open(path) as src:
                    crs_wkt = src.crs_wkt
                file_crs = CRS.from_user_input(crs_wkt) if crs_wkt else CRS.from_epsg(5514)
            except Exception:
                file_crs = CRS.from_epsg(5514)

            crs_dst = CRS.from_user_input(CURRENT_CRS)
            file_bbox = None
            try:
                if file_crs != crs_dst:
                    t2 = Transformer.from_crs(crs_dst, file_crs, always_xy=True)
                    b = target_bbox_geom.bounds
                    tx, ty = t2.transform([b[0], b[2]], [b[1], b[3]])
                    file_bbox = (min(tx), min(ty), max(tx), max(ty))
                else:
                    file_bbox = target_bbox_geom.bounds
            except Exception:
                pass

            gdf_z = gpd.read_file(path, bbox=file_bbox) if file_bbox else gpd.read_file(path)

            # Přiřadíme CRS pokud soubor nemá .prj (gdf_z.crs bude None)
            if gdf_z.crs is None:
                gdf_z = gdf_z.set_crs(file_crs)

            if not gdf_z.empty and gdf_z.crs != crs_dst:
                gdf_z = gdf_z.to_crs(CURRENT_CRS)
            key = fname.rsplit(".", 1)[0]
            zabaged_gdfs[key] = gdf_z
            cb(9, f"ZABAGED OK: {key} — {len(gdf_z)} prvků, CRS={gdf_z.crs}")
        except Exception as e:
            cb(9, f"ZABAGED chyba {fname}: {e}")


    # ISOM
    isom_gdfs = {}
    for path in file_paths.get("isom", []):
        fname = os.path.basename(path)
        try:
            gdf_i = gpd.read_file(path)
            if not gdf_i.empty:
                gdf_i = gdf_i.set_crs(CURRENT_CRS) if gdf_i.crs is None else gdf_i.to_crs(CURRENT_CRS)
            isom_gdfs[fname.rsplit(".", 1)[0]] = gdf_i
            isom_gdfs[fname] = gdf_i
        except Exception as e:
            print(f"[pipeline] ISOM {fname}: {e}")

    # Zpracování dlaždic
    tile_results = []
    for i, tile_bbox in enumerate(tiles):
        result = _process_tile(
            tile_bbox, dtm_tile_files[i], dsm_tile_files[i], dmp_path, tile_params, sym_library,
            _get_osm, zabaged_gdfs, isom_gdfs,
            i, n_tiles, cb,
        )
        tile_results.append(result)
        gc.collect()

    import shutil
    shutil.rmtree(tiles_dir, ignore_errors=True)

    # OSM / ZABAGED REST z vlákna (ZABAGED soubory od uživatele mají přednost,
    # stejně jako dřív, kdy se načítaly až po REST stažení)
    gdf_osm = _get_osm()
    zabaged_gdfs = {**(_zab_future.result() or {}), **zabaged_gdfs}
    _net_pool.shutdown(wait=False)

    # Sloučení výsledků
    cb(80, "Slučuji výsledky dlaždic...")
    merged = _merge_tile_results(tile_results)
    del tile_results
    gc.collect()

    global_extent = (global_minx, global_maxx, global_miny, global_maxy)

    # Ortofoto → zpevněné plochy (501) a zeleň (401). Klasifikace až teď,
    # protože potřebuje OSM (budovy, voda, silnice) jako masky.
    merged["gdf_ortho"] = None
    if _ortho_future is not None:
        rgb_result = _ortho_future.result()
        if rgb_result is not None:
            cb(82, "Klasifikuji ortofoto (zpevněné plochy / zeleň)...")
            merged["gdf_ortho"] = ortho_surface_gdf(
                global_extent, CURRENT_CRS, gdf_osm=gdf_osm,
                rgb_result=rgb_result, progress_cb=lambda m: cb(82, m))
        del rgb_result
        gc.collect()

    # Cache vektorových dat pro pozdější re-render s jiným výběrem vrstev
    # (viz render_from_cache) — bez opětovného zpracování LiDAR dlaždic.
    try:
        with gzip.open(_cache_path(output_dir, job_id), "wb", compresslevel=1) as f:
            pickle.dump({
                "merged": merged,
                "gdf_osm": gdf_osm,
                "zabaged_gdfs": zabaged_gdfs,
                "isom_gdfs": isom_gdfs,
                "global_extent": global_extent,
                "current_crs": CURRENT_CRS,
                "scale": SCALE,
                "paper_format": PAPER_FORMAT,
                "north_rotation": NORTH_ROTATION,
                "layer_visibility": LAYER_VISIBILITY,
                "sym_xml": sym_xml,
            }, f, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception as e:
        print(f"[pipeline] Cache pickle chyba (re-render s jiným výběrem nebude dostupný): {e}")

    # GPKG collector — vytvořen PŘED render_map, aby ho add_vector_layers
    # mohl naplnit ve stejném průchodu jako kreslí PNG. Díky tomu GPKG
    # obsahuje přesně to samé, co se vykreslí (žádná oddělená/neúplná
    # kopie OSM+ZABAGED+ISOM logiky).
    # Do GPKG jde CRS i s posunem na WGS84 (TOWGS84), ať ho OOM při importu
    # rozpozná a nepřesouvá data vůči OSM/GPS podkladům
    export_crs = None
    if CENTER_LON is not None:
        try:
            export_crs = crs_for_oom(CURRENT_CRS, CENTER_LON, CENTER_LAT)
        except Exception as e:
            print(f"[pipeline] CRS pro OOM: {e}")
    collector = OomCollector(current_crs=CURRENT_CRS, scale=SCALE, export_crs=export_crs)

    # Vrstevnice
    for sym_key, layer_key in [
        ("sym101", "base"), ("sym102", "major"), ("sym103", "minor")
    ]:
        gdf_c = merged["contour_layers"].get(layer_key)
        if gdf_c is not None and not gdf_c.empty:
            collector.collect(sym_key, gdf_c, group="contours")

    # Spádovky — v GPKG jako krátké úsečky se symbolem vrstevnice (101/103),
    # ne jako bodové 101.1/103.1: OOM při importu z GPKG neumí nastavit
    # natočení bodu, takže by všechny čárky mířily stejným směrem.
    gdf_slope = merged.get("slope_lines")
    if gdf_slope is not None and not gdf_slope.empty:
        for sym_key, layers in [("sym101", ("base", "major")), ("sym103", ("minor",))]:
            sub = gdf_slope[gdf_slope["layer"].isin(layers)]
            if not sub.empty:
                collector.collect(sym_key, sub, group="contours")

    # Skály
    if merged["gdf_rocks"] is not None and not merged["gdf_rocks"].empty:
        collector.collect("sym201", merged["gdf_rocks"], group="rocks")

    # Mikrotvary
    if merged["depressions"]:
        collector.collect("sym111", gpd.GeoDataFrame(
            geometry=merged["depressions"], crs=CURRENT_CRS), group="contours")
    if merged["knolls"]:
        collector.collect("sym109", gpd.GeoDataFrame(
            geometry=merged["knolls"], crs=CURRENT_CRS), group="contours")
    if merged["pits"]:
        collector.collect("sym112", gpd.GeoDataFrame(
            geometry=merged["pits"], crs=CURRENT_CRS), group="contours")
    if merged["gullies"]:
        collector.collect("sym107", gpd.GeoDataFrame(
            geometry=merged["gullies"], crs=CURRENT_CRS), group="contours")

    # Vegetace — všechny třídy (z LiDAR rastru, mimo vector_layers.py)
    VEG_SYM = {
        "Paseka": "sym403", "Louka": "sym401",
        "Les": "sym405", "Vysoky_porost": "sym406",
        "Stredni_porost": "sym408", "Nizky_porost": "sym410",
    }
    veg = merged["gdf_vegetation"]
    if veg is not None and not veg.empty and "class_name" in veg.columns:
        for class_name, sym_key in VEG_SYM.items():
            subset = veg[veg["class_name"] == class_name]
            if not subset.empty:
                collector.collect(sym_key, subset, group="vegetation")

    # Podrost (šrafy) z mračna bodů
    ug = merged.get("gdf_undergrowth")
    if ug is not None and not ug.empty:
        for class_name, sym_key in UNDERGROWTH_SYM.items():
            subset = ug[ug["class_name"] == class_name]
            if not subset.empty:
                collector.collect(sym_key, subset, group="vegetation")

    # Ortofoto plochy
    gdf_ortho = merged.get("gdf_ortho")
    if gdf_ortho is not None and not gdf_ortho.empty:
        for class_name, sym_key, group in [("Orto_zpevneno", "sym501", "roads"),
                                           ("Orto_zelen", "sym401", "vegetation")]:
            subset = gdf_ortho[gdf_ortho["class_name"] == class_name]
            if not subset.empty:
                collector.collect(sym_key, subset, group=group)

    # Render — add_vector_layers (volaný uvnitř render_map) zároveň
    # naplní collector přesně tím, co kreslí do PNG (OSM + ZABAGED + ISOM).
    cb(85, "Sestavuji mapu...")
    from .renderer import render_map
    output_png = os.path.join(output_dir, f"{job_id}_OMap.png")
    render_result = render_map(
        grid_x=None, grid_y=None,
        dmr_grid_cubic=None,
        dmr_grid_linear=None,
        gdf_vegetation=merged["gdf_vegetation"],
        gdf_rocks=merged["gdf_rocks"],
        contour_layers=merged["contour_layers"],
        slope_lines=merged.get("slope_lines"),
        gdf_undergrowth=merged.get("gdf_undergrowth"),
        depressions=merged["depressions"],
        knolls=merged["knolls"],
        pits=merged["pits"],
        gullies=merged["gullies"],
        gdf_ortho=merged.get("gdf_ortho"),
        gdf_osm=gdf_osm,
        zabaged_gdfs=zabaged_gdfs,
        isom_gdfs=isom_gdfs,
        extent=global_extent,
        clip_polygon=merged["clip_polygon"],
        sym_library=sym_library,
        current_crs=CURRENT_CRS,
        scale=SCALE,
        paper_format=PAPER_FORMAT,
        north_rotation=NORTH_ROTATION,
        layer_visibility=LAYER_VISIBILITY,
        output_png_path=output_png,
        progress_cb=lambda msg: cb(90, msg),
        collector=collector,
        selected_codes=SELECTED_CODES,
    )

    # ISOM vlastní vrstvy — generický fallback i pro kódy, které
    # vector_layers.py explicitně neřeší (klíč = název souboru = kód ISOM)
    for isom_key, gdf_i in isom_gdfs.items():
        if gdf_i is None or gdf_i.empty:
            continue
        clean_key = isom_key.replace(".shp", "").replace(".SHP", "")
        collector.collect(clean_key, gdf_i, group="other")

    # GeoJSON export pro klientský live náhled (výběr vrstev) — vyšší
    # tolerance než finální export, protože jde jen o orientační náhled,
    # ne o přesná data pro OOM (ta jsou v GPKG beze změny).
    vectors_path = None
    try:
        vectors_path = os.path.join(output_dir, f"{job_id}_vectors.geojson")
        collector.export_geojson(vectors_path, simplify_tolerance=2.0)
    except Exception as e:
        print(f"[pipeline] GeoJSON preview export chyba: {e}")
        vectors_path = None

    # Barevná mapa ISOM kódů pro live náhled (VectorPreview) — nezávislé
    # na GeoJSON exportu výše, ať pád jednoho nesrazí druhé.
    colors_path = None
    try:
        colors_path = os.path.join(output_dir, f"{job_id}_colors.json")
        from .exporter import build_color_map
        import json as _json
        with open(colors_path, "w", encoding="utf-8") as f:
            _json.dump(build_color_map(sym_library), f, ensure_ascii=False)
    except Exception as e:
        print(f"[pipeline] Barevná mapa export chyba: {e}")
        colors_path = None

    # GPKG export
    gpkg_path = None
    cb(95, "Exportuji GPKG...")
    try:
        gpkg_path = os.path.join(output_dir, f"{job_id}_OOM.gpkg")
        collector.export(gpkg_path)
    except Exception as e:
        import traceback; traceback.print_exc()
        print(f"[pipeline] GPKG chyba: {e}")
        gpkg_path = None

    elapsed = time.time() - start
    mins, secs = divmod(int(elapsed), 60)
    cb(100, f"Hotovo! Čas: {mins} min {secs} a · {n_tiles} dlaždic")

    result = {
        "png_path": render_result["png_path"],
        "preview_path": render_result.get("preview_path"),
        "gpkg_path": gpkg_path,
        "world_file_path": render_result.get("world_file_path"),
        "vectors_path": vectors_path,
        "colors_path": colors_path,
    }

    release_memory()

    return result
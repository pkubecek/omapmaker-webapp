"""
processor.py — zpracování bodových mračen, interpolace DTM/DSM,
klasifikace vegetace, vektorizace skal. Malé tvary reliéfu: microrelief.py.
Přepsáno z OMapMaker_v7.py bez tkinter závislostí.
"""
import os
import numpy as np
import laspy
import rasterio
import rasterio.features
import rasterio.transform
from rasterio.enums import Resampling
from scipy.interpolate import griddata
from scipy.ndimage import (
    binary_erosion, gaussian_filter, binary_opening, distance_transform_edt,
)
from shapely.geometry import MultiPoint, Polygon, MultiPolygon, shape
from shapely.ops import unary_union
import geopandas as gpd
from pyproj import CRS, Transformer

from .laz_thin import cell_mean, class_mask


# ---------------------------------------------------------------------------
# Jednorázové načtení LAZ pro všechny dlaždice (místo čtení celého souboru
# znovu pro každou dlaždici). Body se během jediného průchodu rozdělí do
# dočasných binárních souborů po dlaždicích (float64 x,y,z) — v RAM se
# nedrží celé mračno, jen jeden chunk.
# ---------------------------------------------------------------------------

def _source_crs_of(fh):
    """CRS z hlavičky LAZ; GUGiK LAZ CRS nemá → detekce z rozsahu souřadnic."""
    try:
        source_crs = fh.header.parse_crs()
        if source_crs is None:
            raise ValueError("No CRS")
    except Exception:
        source_crs = CRS.from_epsg(5514)
    # EPSG:5514 má záporné souřadnice; EPSG:2180 kladné ~140k-900k
    if source_crs.equals(CRS.from_epsg(5514)) and float(fh.header.x_min) > 0:
        source_crs = CRS.from_epsg(2180)
    return source_crs


def split_points_to_tiles(laz_path: str, target_crs_code: str, tile_boxes: list,
                          out_dir: str, kind: str = "dtm", margin: float = 0.0,
                          cell: float = 1.0,
                          progress_cb=None) -> list:
    """
    Přečte LAZ JEDNOU a body rozdělí do souborů po dlaždicích.

    kind: "dtm" → jen terén (třídy 2, 8); "dsm" → vše kromě šumu (třída 7)
    tile_boxes: [(x0, x1, y0, y1), ...] v cílovém CRS (bbox dlaždice vč. překryvu)
    margin: rozšíření bboxu dlaždice (m) — u DSM, ať interpolace nemá díry u okraje
    Vrací seznam cest (jedna na dlaždici) k souborům s float64 trojicemi x,y,z.

    Body se rovnou průměrují po buňkách `cell` (laz_thin) — hustota nezávisí
    na velikosti oblasti a hustá mračna nezaplní disk.
    """
    def _cb(msg):
        print(f"[processor] {msg}")
        if progress_cb:
            progress_cb(msg)

    os.makedirs(out_dir, exist_ok=True)
    boxes = [(x0 - margin, x1 + margin, y0 - margin, y1 + margin) for (x0, x1, y0, y1) in tile_boxes]
    paths = [os.path.join(out_dir, f"{kind}_{i}.bin") for i in range(len(boxes))]
    files = [open(p, "wb") for p in paths]
    counts = [0] * len(boxes)

    gx0 = min(b[0] for b in boxes); gx1 = max(b[1] for b in boxes)
    gy0 = min(b[2] for b in boxes); gy1 = max(b[3] for b in boxes)

    try:
        with laspy.open(laz_path) as fh:
            source_crs = _source_crs_of(fh)
            transformer = None
            try:
                target_crs_obj = CRS.from_string(target_crs_code)
                if source_crs != target_crs_obj:
                    transformer = Transformer.from_crs(source_crs, target_crs_obj, always_xy=True)
            except Exception as e:
                print(f"[processor] Varování transformace {kind}: {e}")

            _cb(f"{kind.upper()}: {fh.header.point_count:,} bodů v souboru, buňka {cell:g} m")
            cx_is_easting = None   # detekce prohozených os (outcome-based, jednou za soubor)

            for chunk in fh.chunk_iterator(1_000_000):
                clas = np.array(chunk.classification)
                keep = class_mask(kind, clas)
                n_keep = int(np.count_nonzero(keep))
                if n_keep == 0:
                    continue

                cx = np.array(chunk.x[keep])
                cy = np.array(chunk.y[keep])
                cz = np.array(chunk.z[keep])
                if transformer:
                    cx, cy = transformer.transform(cx, cy)

                if cx_is_easting is None:
                    n_sample = min(20_000, len(cx))
                    sx, sy = cx[:n_sample], cy[:n_sample]
                    hits_normal = int(np.sum((sx >= gx0) & (sx <= gx1) & (sy >= gy0) & (sy <= gy1)))
                    hits_swapped = int(np.sum((sy >= gx0) & (sy <= gx1) & (sx >= gy0) & (sx <= gy1)))
                    cx_is_easting = True if (hits_normal == 0 and hits_swapped == 0) else hits_normal >= hits_swapped
                    _cb(f"Detekce os {kind.upper()}: chunk.x={'easting' if cx_is_easting else 'northing'} "
                        f"(shod: normal={hits_normal}, swapped={hits_swapped})")
                if not cx_is_easting:
                    cx, cy = cy, cx

                for i, (bx0, bx1, by0, by1) in enumerate(boxes):
                    m = (cx >= bx0) & (cx <= bx1) & (cy >= by0) & (cy <= by1)
                    k = int(np.count_nonzero(m))
                    if k:
                        pts = np.column_stack(cell_mean(cx[m], cy[m], cz[m], cell))
                        files[i].write(pts.astype(np.float64).tobytes())
                        counts[i] += len(pts)
    finally:
        for f in files:
            f.close()

    _cb(f"{kind.upper()} načteno jednou pro {len(boxes)} dlaždic: {sum(counts):,} bodů")
    return paths


# Podíl bodů mimo terén, od kterého se mračno dá použít jako povrch (DSM)
MIN_SURFACE_SHARE = 0.01


def has_surface_points(laz_path: str) -> bool:
    """Obsahuje mračno i něco jiného než terén a šum (vegetaci, budovy…)?
    Rozhoduje, jestli jeden nahraný soubor může posloužit jako DMR i DMP."""
    from .laz_thin import class_mask
    with laspy.open(laz_path) as fh:
        need = max(1, int(fh.header.point_count * MIN_SURFACE_SHARE))
        found = 0
        for chunk in fh.chunk_iterator(1_000_000):
            clas = np.array(chunk.classification)
            found += int(np.count_nonzero(class_mask("dsm", clas) & ~class_mask("dtm", clas)))
            if found >= need:
                return True
    return False


def read_tile_points(path: str) -> np.ndarray:
    """Načte body dlaždice (N×3 float64). Prázdný/neexistující soubor → (0,3)."""
    if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
        return np.empty((0, 3))
    return np.fromfile(path, dtype=np.float64).reshape(-1, 3)


def _grid_axes(min_x, max_x, min_y, max_y, pixel_size):
    """
    Mřížka jako v np.mgrid[min_x:max_x:pixel_size, min_y:max_y:pixel_size],
    ale grid_x/grid_y jsou jen broadcast POHLEDY (bez alokace 2× ~100 MB).
    Pro čtení (.shape, .min(), indexace, aritmetika) se chovají jako plné pole.
    """
    xs = np.mgrid[min_x:max_x:pixel_size]
    ys = np.mgrid[min_y:max_y:pixel_size]
    shape = (len(xs), len(ys))
    grid_x = np.broadcast_to(xs[:, None], shape)
    grid_y = np.broadcast_to(ys[None, :], shape)
    return grid_x, grid_y, xs, ys


def _eval_blocks(interp, xs_shifted, ys_shifted, block_rows=256):
    """Vyhodnotí interpolátor po pásech řádků — bez obřího pole souřadnic všech pixelů."""
    out = np.empty((len(xs_shifted), len(ys_shifted)), dtype=np.float64)
    for i0 in range(0, len(xs_shifted), block_rows):
        i1 = min(i0 + block_rows, len(xs_shifted))
        gx = np.broadcast_to(xs_shifted[i0:i1, None], (i1 - i0, len(ys_shifted)))
        gy = np.broadcast_to(ys_shifted[None, :], (i1 - i0, len(ys_shifted)))
        out[i0:i1] = interp(gx, gy)
    return out


# Strop bodů na dlaždici (triangulace roste s počtem bodů); nad ním hrubší buňky
DTM_TILE_MAX_POINTS = 1_200_000


def dtm_grids_from_points(pts_xyz: np.ndarray, pixel_size: float = 0.5,
                          sigma_smooth: float = 4, cell: float = 1.0,
                          progress_cb=None) -> tuple:
    """
    DTM dlaždice: průměr bodů po buňkách → triangulace → lineární interpolace,
    pro vrstevnice navíc gaussovské vyhlazení.

    Kubická interpolace se nepoužívá: šum měření mezi body překmitává, takže po
    vyhlazení vycházela proti známému terénu HŮŘ než lineární (RMSE 3,7 vs.
    2,6 cm) a zabrala třetinu času.

    Vrací: (dmr_grid_smooth, dmr_grid_linear, grid_x, grid_y, extent, points, z)
    """
    from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator

    def _cb(msg):
        print(f"[processor] {msg}")
        if progress_cb:
            progress_cb(msg)

    if len(pts_xyz) == 0:
        raise ValueError("DTM neobsahuje žádné body klasifikované jako terén (třídy 2, 8).")

    pts_xyz = pts_xyz[np.isfinite(pts_xyz).all(axis=1)]
    n_raw = len(pts_xyz)
    x, y, z = cell_mean(pts_xyz[:, 0], pts_xyz[:, 1], pts_xyz[:, 2], cell)
    if len(x) > DTM_TILE_MAX_POINTS:
        cell *= (len(x) / DTM_TILE_MAX_POINTS) ** 0.5 * 1.05
        x, y, z = cell_mean(pts_xyz[:, 0], pts_xyz[:, 1], pts_xyz[:, 2], cell)
    _cb(f"DTM dlaždice: {n_raw:,} bodů → {len(x):,} (buňka {cell:.1f} m)")

    buffer_dist = pixel_size
    min_x, max_x = x.min() - buffer_dist, x.max() + buffer_dist
    min_y, max_y = y.min() - buffer_dist, y.max() + buffer_dist
    extent = (min_x, max_x, min_y, max_y)
    grid_x, grid_y, xs, ys = _grid_axes(min_x, max_x, min_y, max_y, pixel_size)

    points = np.column_stack((x, y))
    shift = points.mean(axis=0)
    pts_shifted = points - shift
    xs_sh, ys_sh = xs - shift[0], ys - shift[1]

    _cb("Triangulace a interpolace DTM...")
    dmr_linear = _eval_blocks(LinearNDInterpolator(pts_shifted, z), xs_sh, ys_sh)
    mask_nan = np.isnan(dmr_linear)
    filled = dmr_linear
    if np.any(mask_nan):
        ii, jj = np.nonzero(mask_nan)
        filled = dmr_linear.copy()
        filled[mask_nan] = NearestNDInterpolator(pts_shifted, z)(xs_sh[ii], ys_sh[jj])
        if mask_nan.all():
            dmr_linear = filled
    dmr_grid = gaussian_filter(filled, sigma=sigma_smooth)

    return dmr_grid, dmr_linear, grid_x, grid_y, extent, points, z


# ---------------------------------------------------------------------------
# Výška porostu v hrubší mřížce
# ---------------------------------------------------------------------------

def _block_mean(a: np.ndarray, k: int) -> np.ndarray:
    """Průměr bloků k×k (NaN se ignorují); neúplné bloky na kraji zůstávají."""
    nx, ny = -(-a.shape[0] // k), -(-a.shape[1] // k)
    pad = np.pad(a, ((0, nx * k - a.shape[0]), (0, ny * k - a.shape[1])), constant_values=np.nan)
    ok = np.isfinite(pad)
    s = np.where(ok, pad, 0.0).reshape(nx, k, ny, k).sum(axis=(1, 3))
    n = ok.reshape(nx, k, ny, k).sum(axis=(1, 3))
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, s / n, np.nan)


def vegetation_height_grid(dmr_linear: np.ndarray, extent: tuple, pixel_size: float,
                           cell: float, scale: float,
                           dsm_points: np.ndarray | None = None,
                           dmp_grid: np.ndarray | None = None) -> tuple:
    """
    Výška porostu (DSM − DTM) v buňkách `cell` m. Vrací (height, transform);
    osy height jsou (x, y) jako u ostatních gridů, transform patří k
    np.flipud(height.T).

    - DSM = průměr všech bodů v buňce (dřív interpolace z proředěných bodů)
    - medián v okně ~0,7 mm na mapě: mezery mezi korunami zmizí, ale hrana lesa
      zůstane ostrá — interpolace přes hranu dřív kolem každého lesa kreslila
      falešné prstence 410/408/406
    """
    from scipy.ndimage import distance_transform_edt, median_filter
    k = max(1, int(round(cell / pixel_size)))
    cell = k * pixel_size
    # vzorek i gridu leží v min + i*pixel → hrana první buňky je o půl pixelu dřív
    x0, y0 = extent[0] - pixel_size / 2, extent[2] - pixel_size / 2
    ground = _block_mean(dmr_linear, k)
    nx, ny = ground.shape

    if dsm_points is not None:
        if len(dsm_points) == 0:
            raise ValueError("DSM neobsahuje platná data.")
        i = np.floor((dsm_points[:, 0] - x0) / cell).astype(np.int64)
        j = np.floor((dsm_points[:, 1] - y0) / cell).astype(np.int64)
        ok = (i >= 0) & (i < nx) & (j >= 0) & (j < ny) & np.isfinite(dsm_points[:, 2])
        key = i[ok] * ny + j[ok]
        cnt = np.bincount(key, minlength=nx * ny)
        with np.errstate(invalid="ignore", divide="ignore"):
            surface = np.bincount(key, weights=dsm_points[ok, 2], minlength=nx * ny) / cnt
        surface = surface.reshape(nx, ny)
    else:
        surface = _block_mean(dmp_grid, k)

    height = np.clip(surface - ground, 0, None)
    holes = ~np.isfinite(height)
    if holes.all():
        raise ValueError("DSM se nepřekrývá s dlaždicí.")
    if holes.any():
        idx = distance_transform_edt(holes, return_distances=False, return_indices=True)
        height = height[tuple(idx)]
    win = int(round(0.7e-3 * scale / cell)) | 1
    height = median_filter(height, size=max(3, win), mode="nearest")
    # na celé cm dolů: stejná hodnota se ukládá pro pozdější přepočet (tuning.py)
    # a „výška < hranice třídy“ přitom platí dál
    height = np.floor(height * 100 + 1e-6) / 100
    height[~np.isfinite(ground)] = np.nan

    transform = rasterio.transform.from_origin(x0, y0 + ny * cell, cell, cell)
    return height, transform


# ---------------------------------------------------------------------------
# DSM (DMP) loading
# ---------------------------------------------------------------------------

def load_dmp_grid(dmp_path: str, grid_x: np.ndarray, grid_y: np.ndarray,
                  extent: tuple, target_crs_code: str,
                  progress_cb=None) -> np.ndarray:
    """Načte DSM (.las/.laz nebo .tif) a interpoluje na stejnou mřížku jako DTM."""
    def _cb(msg):
        print(f"[processor] {msg}")
        if progress_cb:
            progress_cb(msg)

    _cb(f"Načítám DSM: {os.path.basename(dmp_path)}")
    MAX_POINTS = 2_500_000
    ext = os.path.splitext(dmp_path)[1].lower()

    if ext in (".las", ".laz"):
        xs, ys, zs = [], [], []
        transformer = None
        with laspy.open(dmp_path) as fh:
            try:
                source_crs = fh.header.parse_crs()
                if source_crs is None:
                    source_crs = CRS.from_epsg(5514)
            except Exception:
                source_crs = CRS.from_epsg(5514)

            # Detekce CRS z souřadnic
            if source_crs.equals(CRS.from_epsg(5514)) and float(fh.header.x_min) > 0:
                source_crs = CRS.from_epsg(2180)

            try:
                target_crs_obj = CRS.from_string(target_crs_code)
                if source_crs != target_crs_obj:
                    transformer = Transformer.from_crs(source_crs, target_crs_obj, always_xy=True)
            except Exception:
                pass

            total = fh.header.point_count
            fraction = min(1.0, MAX_POINTS / total) if total > 0 else 1.0

            for chunk in fh.chunk_iterator(500_000):
                cx = np.array(chunk.x)
                cy = np.array(chunk.y)
                cz = np.array(chunk.z)
                cc = np.array(chunk.classification)
                valid_mask = cc != 7
                if fraction < 1.0:
                    valid_mask &= np.random.rand(len(cx)) < fraction
                if np.any(valid_mask):
                    cx, cy, cz = cx[valid_mask], cy[valid_mask], cz[valid_mask]
                    if transformer:
                        cx, cy = transformer.transform(cx, cy)
                    xs.append(cx)
                    ys.append(cy)
                    zs.append(cz)

        if not xs:
            raise ValueError("DSM neobsahuje platná data.")

        x = np.concatenate(xs)
        y = np.concatenate(ys)
        z = np.concatenate(zs)
        pts = np.vstack((x, y)).T
        valid = np.isfinite(pts).all(axis=1) & np.isfinite(z)
        pts, z = pts[valid], z[valid]

    elif ext in (".tif", ".tiff"):
        with rasterio.open(dmp_path) as src:
            total_px = src.width * src.height
            if total_px > MAX_POINTS:
                scale = (MAX_POINTS / total_px) ** 0.5
                nw, nh = int(src.width * scale), int(src.height * scale)
                data = src.read(1, out_shape=(nh, nw), resampling=Resampling.bilinear)
                transform = src.transform * src.transform.scale(src.width / nw, src.height / nh)
            else:
                data = src.read(1)
                transform = src.transform
            rows, cols = np.indices(data.shape)
            xs2, ys2 = rasterio.transform.xy(transform, rows.flatten(), cols.flatten())
            z = data.flatten()
            if src.nodata is not None:
                mask = z != src.nodata
                x, y = np.array(xs2)[mask], np.array(ys2)[mask]
                z = z[mask]
            else:
                x, y = np.array(xs2), np.array(ys2)
        pts = np.vstack((x, y)).T
        valid = np.isfinite(pts).all(axis=1) & np.isfinite(z)
        pts, z = pts[valid], z[valid]
    else:
        raise ValueError(f"Nepodporovaný formát DSM: {ext}")

    _cb("Interpoluji DSM...")
    shift_x = np.mean(pts[:, 0])
    shift_y = np.mean(pts[:, 1])
    pts_shifted = pts - np.array([shift_x, shift_y])
    gx_shifted = grid_x - shift_x
    gy_shifted = grid_y - shift_y

    dmp_grid = griddata(pts_shifted, z, (gx_shifted, gy_shifted), method="linear")
    if np.isnan(dmp_grid).all():
        dmp_grid = griddata(pts_shifted, z, (gx_shifted, gy_shifted), method="nearest")

    return dmp_grid


# ---------------------------------------------------------------------------
# Vegetation classification
# ---------------------------------------------------------------------------

def _chaikin_ring(coords: np.ndarray, iterations: int = 4) -> np.ndarray:
    """
    Chaikinovo ořezávání rohů na uzavřeném kruhu souřadnic.
    Každou hranu v každé iteraci nahradí dvěma body (25 % a 75 % podél hrany) —
    limitně se blíží hladké (kvadratické B-spline) křivce bez ostrých rohů.
    """
    coords = np.asarray(coords, dtype=float)
    if len(coords) >= 2 and np.allclose(coords[0], coords[-1]):
        coords = coords[:-1]
    if len(coords) < 3:
        return np.vstack([coords, coords[0]]) if len(coords) else coords
    for _ in range(iterations):
        n = len(coords)
        new_pts = np.empty((n * 2, 2))
        p0 = coords
        p1 = np.roll(coords, -1, axis=0)
        new_pts[0::2] = 0.75 * p0 + 0.25 * p1
        new_pts[1::2] = 0.25 * p0 + 0.75 * p1
        coords = new_pts
    return np.vstack([coords, coords[0]])


def _chaikin_smooth_geom(geom, iterations: int = 4):
    """Aplikuje Chaikinovo vyhlazení na exterior i interior kruhy Polygonu/MultiPolygonu."""
    if geom is None or geom.is_empty:
        return geom

    def _smooth_poly(poly):
        try:
            ext = _chaikin_ring(np.asarray(poly.exterior.coords), iterations)
            ints = [_chaikin_ring(np.asarray(r.coords), iterations) for r in poly.interiors]
            new_poly = Polygon(ext, ints)
            return new_poly if new_poly.is_valid else new_poly.buffer(0)
        except Exception:
            return poly

    if geom.geom_type == "Polygon":
        return _smooth_poly(geom)
    elif geom.geom_type == "MultiPolygon":
        return MultiPolygon([_smooth_poly(p) for p in geom.geoms if not p.is_empty])
    return geom


def classify_vegetation(vegetation_height: np.ndarray, bins: list,
                         transform, scale: float = 15_000,
                         progress_cb=None) -> gpd.GeoDataFrame:
    """
    Klasifikuje výšku vegetace do tříd a vektorizuje polygony.
    bins: [b1, b2, b3, b4] — hranice výšek v metrech
    scale: měřítko, pro které platí rozměry normy (geo_ref.isom_scale)
    Generalizace podle minimálních rozměrů: pásy užší než ~0,4 mm a plochy menší než
    1 mm² se přičlení k okolí (dřív se jen vypustily a zbyly po nich bílé díry).
    """
    def _cb(msg):
        print(f"[processor] {msg}")
        if progress_cb:
            progress_cb(msg)

    _cb("Klasifikuji vegetaci...")
    full_bins = [-1, 0] + list(bins)
    class_names = {
        1: "Paseka", 2: "Louka", 3: "Nizky_porost",
        4: "Stredni_porost", 5: "Vysoky_porost", 6: "Les",
    }

    classified_raster_raw = np.digitize(
        np.nan_to_num(vegetation_height, nan=-9999), full_bins
    ).astype(np.int32)

    cell = abs(transform.a)
    mm = scale / 1000.0                  # 1 mm na mapě v metrech
    valid = classified_raster_raw > 0
    struct = np.ones((3, 3), dtype=bool)
    it = max(1, int(round(0.4 * mm / cell / 2)))
    core = np.zeros(classified_raster_raw.shape, dtype=np.uint8)
    for c in np.unique(classified_raster_raw[valid]):
        core[binary_opening(classified_raster_raw == c, structure=struct, iterations=it)] = c
    gaps = valid & (core == 0)
    if gaps.any() and core.any():
        idx = distance_transform_edt(core == 0, return_distances=False, return_indices=True)
        core = np.where(gaps, core[tuple(idx)], core)

    classified_raster = np.ascontiguousarray(np.flipud(core.T))
    min_px = int(1.0 * mm ** 2 / cell ** 2)
    if min_px > 1 and core.any():
        classified_raster = rasterio.features.sieve(
            classified_raster, size=min_px, mask=classified_raster != 0, connectivity=4)
    min_area = 0.5 * mm ** 2             # zbytky bez většího souseda
    mask = classified_raster != 0

    try:
        results = rasterio.features.shapes(classified_raster, mask=mask, transform=transform)
        features = []
        for geom, value in results:
            class_id = int(value)
            if class_id == 0:
                continue
            features.append({
                "geometry": shape(geom),
                "class_id": class_id,
                "class_name": class_names.get(class_id, "Neznama"),
            })
        if not features:
            return gpd.GeoDataFrame(columns=["class_name", "class_id", "geometry"])

        gdf = gpd.GeoDataFrame(features)
        gdf = gdf[gdf.geometry.area >= min_area]
        gdf.geometry = gdf.geometry.simplify(max(0.5, 0.6 * cell), preserve_topology=True)
        dissolved = gdf.dissolve(by="class_name", aggfunc="first").reset_index()

        # Zaoblení hran — rastrová vektorizace dává "schodovité" polygony.
        # Dilatace + eroze se zaoblenými rohy (round join) hrany vyhladí a zakulatí,
        # aniž by se polygon výrazně zvětšil nebo zmenšil.
        SMOOTH_DIST = min(3.0, 0.3 * mm)  # metry — vyšší = kulatější, ale méně přesné hranice
        dissolved.geometry = (
            dissolved.geometry
            .buffer(SMOOTH_DIST, join_style="round")
            .buffer(-SMOOTH_DIST, join_style="round")
        )
        dissolved.geometry = dissolved.geometry.simplify(0.5, preserve_topology=True)
        dissolved = dissolved[~dissolved.geometry.is_empty]

        # Chaikinovo ořezávání rohů — z pořád hranatého (byť zaobleného) polygonu
        # udělá skutečně hladkou křivku bez jediného ostrého lomu.
        # POZOR: simplify() se NESMÍ volat po Chaikinu, znovu by vytvořil ostré rohy.
        CHAIKIN_ITERATIONS = 4
        dissolved["geometry"] = dissolved.geometry.apply(
            lambda g: _chaikin_smooth_geom(g, iterations=CHAIKIN_ITERATIONS)
        )
        dissolved = dissolved[~dissolved.geometry.is_empty]

        _cb(f"Vegetace vektorizována: {len(dissolved)} tříd")
        return dissolved
    except Exception as e:
        _cb(f"Chyba vektorizace vegetace: {e}")
        return gpd.GeoDataFrame(columns=["class_name", "class_id", "geometry"])


# ---------------------------------------------------------------------------
# Rock / cliff detection
# ---------------------------------------------------------------------------

def rock_slope(dmr_grid: np.ndarray, pixel_size_x: float, pixel_size_y: float) -> np.ndarray:
    """Sklon terénu ve stupních; u okraje dat a mimo ně 0. Místa bez dat = NaN."""
    dy, dx = np.gradient(dmr_grid, pixel_size_y, pixel_size_x)
    slope = np.rad2deg(np.arctan(np.hypot(dx, dy)))
    slope[~binary_erosion(np.isfinite(dmr_grid), iterations=7)] = 0.0
    return slope


def vectorize_rocks(grid_x: np.ndarray, grid_y: np.ndarray,
                    dmr_grid: np.ndarray, transform,
                    slope_threshold_deg: float = 54,
                    progress_cb=None, slope: np.ndarray | None = None) -> gpd.GeoDataFrame:
    """Detekuje skalní srázy podle sklonu terénu. Místa bez dat = NaN.
    `slope` = už spočtený rock_slope, ať se nepočítá dvakrát."""
    def _cb(msg):
        print(f"[processor] {msg}")
        if progress_cb:
            progress_cb(msg)

    _cb("Vektorizuji skály...")
    pixel_size_x = abs(transform.a)
    pixel_size_y = abs(transform.e)

    if slope is None:
        slope = rock_slope(dmr_grid, pixel_size_x, pixel_size_y)
    rock_mask_raw = slope > slope_threshold_deg

    rock_area = rock_mask_raw.astype(np.int32).T
    rock_area = np.flipud(rock_area)

    pixel_area = pixel_size_x * pixel_size_y
    min_area = 10 * pixel_area

    if not np.any(rock_area):
        return gpd.GeoDataFrame(columns=["class_name", "geometry"])

    try:
        results = rasterio.features.shapes(rock_area, mask=(rock_area != 0), transform=transform)
        features = [{"geometry": shape(geom), "class_name": "Skala"} for geom, _ in results]
        if not features:
            return gpd.GeoDataFrame(columns=["class_name", "geometry"])
        gdf = gpd.GeoDataFrame(features)
        gdf = gdf[gdf.geometry.area >= min_area]
        gdf.geometry = gdf.geometry.buffer(0.4)
        dissolved = gdf.dissolve(by="class_name").reset_index()

        # Zaoblení hran — stejný princip jako u vegetace, ale s menším poloměrem:
        # skalní útvary bývají menší a detailnější, velký SMOOTH_DIST by je smazal.
        ROCK_SMOOTH_DIST = 1.0  # metry
        dissolved.geometry = (
            dissolved.geometry
            .buffer(ROCK_SMOOTH_DIST, join_style="round")
            .buffer(-ROCK_SMOOTH_DIST, join_style="round")
        )
        dissolved.geometry = dissolved.geometry.simplify(0.3, preserve_topology=True)
        dissolved = dissolved[~dissolved.geometry.is_empty]

        # Chaikinovo ořezávání rohů — hladká křivka bez ostrých lomů.
        # POZOR: simplify() se NESMÍ volat po Chaikinu, znovu by vytvořil ostré rohy.
        ROCK_CHAIKIN_ITERATIONS = 3
        dissolved["geometry"] = dissolved.geometry.apply(
            lambda g: _chaikin_smooth_geom(g, iterations=ROCK_CHAIKIN_ITERATIONS)
        )
        dissolved = dissolved[~dissolved.geometry.is_empty]

        _cb("Skály vektorizovány")
        return dissolved
    except Exception as e:
        _cb(f"Chyba vektorizace skal: {e}")
        return gpd.GeoDataFrame(columns=["class_name", "geometry"])


# ---------------------------------------------------------------------------
# Clip polygon from DTM points
# ---------------------------------------------------------------------------

def make_clip_polygon(points: np.ndarray):
    """Vytvoří konvexní obal z DTM bodů pro ořez vrstev."""
    try:
        safe = points[np.isfinite(points).all(axis=1)]
        poly = MultiPoint(safe).convex_hull
        if not poly.is_valid:
            poly = poly.buffer(0)
        return poly
    except Exception as e:
        print(f"[processor] Clip polygon error: {e}")
        return None
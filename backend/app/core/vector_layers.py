"""
vector_layers.py — mapování OSM / ZABAGED® / vlastních ISOM vrstev na symboly.
Přepsáno z OMapMaker_v7.py — logika filtrování odpovídá originálu.
"""
import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from .symbols import SymbolLibrary, plot_symbol, pt2m
from .exporter import _oom_isom_code
from .sprint_osm import (SPRINT_MAX_SCALE, build_sprint_layers,
                         sprint_building_mask, sprint_canopy_mask)


def _get_col(df, col):
    if col in df.columns:
        return df[col].fillna("")
    return pd.Series([""] * len(df), index=df.index)


def _merge_touching(gdf, snap_m=0.05):
    """Sloučí polygony, které se dotýkají nebo překrývají (typicky řadové
    domy / bloky budov z OSM i ZABAGED), do jednoho polygonu. Mezery do
    `snap_m` metrů (nepřesná digitalizace sousedních budov) se zacelí
    buffer(+snap) → union → buffer(-snap) s mitre spoji, aby rohy zůstaly ostré.
    Budovy dotýkající se jen v jednom bodě zůstanou samostatné.
    Vrací GeoDataFrame jen s geometrií (atributy se pro 521 nepoužívají)."""
    if gdf is None or gdf.empty:
        return gdf
    polys = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
    if polys.empty:
        return gdf
    geoms = polys.geometry.make_valid() if hasattr(polys.geometry, "make_valid") else polys.geometry.buffer(0)
    projected = gdf.crs is not None and gdf.crs.is_projected
    try:
        if projected and snap_m > 0:
            merged = geoms.buffer(snap_m, join_style=2).union_all() \
                if hasattr(geoms, "union_all") else geoms.buffer(snap_m, join_style=2).unary_union
            merged = merged.buffer(-snap_m, join_style=2)
        else:
            merged = geoms.union_all() if hasattr(geoms, "union_all") else geoms.unary_union
    except Exception:
        return gdf
    out = gpd.GeoDataFrame(geometry=[merged], crs=gdf.crs).explode(index_parts=False)
    out = out[out.geometry.geom_type == "Polygon"]
    out = out[~out.geometry.is_empty & (out.geometry.area > 0)]
    return out.reset_index(drop=True)


def _clip(gdf, extent):
    if gdf is None or gdf.empty:
        return gdf
    try:
        return gpd.clip(gdf, box(extent[0], extent[2], extent[1], extent[3]))
    except Exception:
        return gdf


def add_vector_layers(
    ax, gdf, extent, zabaged_gdfs, dmr_grid, grid_x, grid_y,
    visibility, isom_gdfs, sym_library: SymbolLibrary, current_crs: str,
    collector=None,
    selected_codes: set | None = None,
    scale: float = 10_000,
):
    print(f"[vector_layers] extent={extent}")
    print(f"[vector_layers] ZABAGED klíče: {list(zabaged_gdfs.keys())}")
    for k, v in zabaged_gdfs.items():
        if v is not None:
            print(f"[vector_layers]   {k}: {len(v)} prvků, CRS={v.crs}, bounds={v.total_bounds}")
        else:
            print(f"[vector_layers]   {k}: None")
    print(f"[vector_layers] visibility={visibility}")

    gdf = _clip(gdf, extent)
    for k in list(zabaged_gdfs.keys()):
        before = len(zabaged_gdfs[k]) if zabaged_gdfs[k] is not None else 0
        zabaged_gdfs[k] = _clip(zabaged_gdfs[k], extent)
        after = len(zabaged_gdfs[k]) if zabaged_gdfs[k] is not None and not zabaged_gdfs[k].empty else 0
        print(f"[vector_layers]   clip {k}: {before} → {after} prvků")

    if (gdf is None or gdf.empty) and not zabaged_gdfs and not isom_gdfs:
        return

    _CLIFF_SYMS = {"sym104", "sym201", "sym202"}

    _current_group = {"name": None}

    def _section(name, default=True):
        """Označí aktuální sekci (kvůli group tagu do collectoru) a vrátí
        stejnou hodnotu jako dřívější `visibility.get(name, default)`."""
        _current_group["name"] = name
        return visibility.get(name, default)

    def _mask_subset(mask, src_gdf, to_mask=True):
        """Stejná logika výběru jako na začátku pm() - použito pro 505, kde
        potřebujeme z vybraného podmnožiny navíc odvodit posunuté hranové
        linie, ale bez toho, aby se posunuté (synteticky vytvořené) geometrie
        sbíraly do GPKG/preview."""
        if src_gdf is None or src_gdf.empty:
            return None
        if to_mask:
            if mask is None:
                return None
            if isinstance(mask, (pd.Series, gpd.GeoSeries)):
                mask = mask.reindex(src_gdf.index).fillna(False)
            subset = src_gdf[mask].copy()
        else:
            subset = src_gdf.copy()
        return subset if not subset.empty else None

    def _offset_border_lines(subset, offset_m):
        """Pro 505 (nezpevněná pěšina): vrátí GeoDataFrame se dvěma
        rovnoběžnými liniemi posunutými o `offset_m` na obě strany od
        původní linie - pro černé čárkované okraje po stranách plné hnědé
        linie."""
        if subset is None or subset.empty or not offset_m:
            return None
        out_geoms = []
        for geom in subset.geometry:
            if geom is None or geom.is_empty:
                continue
            parts = [geom] if geom.geom_type == "LineString" else list(getattr(geom, "geoms", [geom]))
            for line in parts:
                if not hasattr(line, "offset_curve"):
                    continue
                for side in (offset_m, -offset_m):
                    try:
                        off = line.offset_curve(side)
                        if off is not None and not off.is_empty:
                            out_geoms.append(off)
                    except Exception:
                        continue
        if not out_geoms:
            return None
        return gpd.GeoDataFrame(geometry=out_geoms, crs=subset.crs)

    def pm(sym_key, zorder, mask, src_gdf, to_mask=True):
        if src_gdf is None or src_gdf.empty:
            return
        if to_mask:
            if mask is None:
                return
            if isinstance(mask, (pd.Series, gpd.GeoSeries)):
                mask = mask.reindex(src_gdf.index).fillna(False)
            subset = src_gdf[mask].copy()
        else:
            subset = src_gdf.copy()
        if subset.empty:
            return

        code = _oom_isom_code(sym_key)
        should_draw = ax is not None and (selected_codes is None or code in selected_codes)

        # Pro cliff symboly předej DMR grid pro správný směr fousku
        if should_draw:
            if sym_key in _CLIFF_SYMS:
                plot_symbol(ax, sym_key, subset, zorder, sym_library, current_crs,
                            dmr_grid=dmr_grid, grid_x=grid_x, grid_y=grid_y, scale=scale)
            else:
                plot_symbol(ax, sym_key, subset, zorder, sym_library, current_crs, scale=scale)

        # Sbírá se VŽDY, nezávisle na výběru — vektorová data pro GPKG a pro
        # GeoJSON preview musí obsahovat kompletní sadu, filtruje se jen
        # samotné kreslení do PNG.
        if collector is not None:
            collector.collect(sym_key, subset, group=_current_group["name"])

    def pm_border(sym_key, zorder, mask, src_gdf, offset_m, to_mask=True):
        """Jako pm(), ale místo původní geometrie vykreslí dvě rovnoběžné
        linie posunuté o offset_m na obě strany - pro 505 (černé čárkované
        okraje po stranách plné hnědé linie). Nekolektuje se do GPKG/preview,
        protože jde jen o vizuální efekt, ne o reálnou geometrii prvku.

        Pokud aktuální sym_library (symbols10/15.xml) tenhle "b" symbol vůbec
        nedefinuje - typicky proto, že ISOM 505 se kreslí jako jedna prostá
        čárkovaná čára bez odsazených okrajů - přeskočí se úplně, ať se
        nekreslí nestylovaná výchozí čára. Základní sym505 se nakreslí
        normálně přes pm() bez ohledu na tohle."""
        if ax is None or (selected_codes is not None and _oom_isom_code(sym_key) not in selected_codes):
            return
        if not sym_library or not sym_library.has(sym_key):
            return
        subset = _mask_subset(mask, src_gdf, to_mask=to_mask)
        border_gdf = _offset_border_lines(subset, offset_m)
        if border_gdf is not None and not border_gdf.empty:
            plot_symbol(ax, sym_key, border_gdf, zorder, sym_library, current_crs, scale=scale)

    def border_offset_m(fill_key):
        """Vzdálenost osy čárkovaného okraje 505 od osy cesty (m): okraj
        začíná přesně tam, kde končí hnědá výplň."""
        width = 0.0
        for key in (fill_key, "sym505b"):
            sym = sym_library.get(key) if sym_library else None
            width += float(sym["props"].get("linewidth", 0)) if sym else 0.0
        return pt2m(width / 2, scale)

    if gdf is not None and not gdf.empty:
        gdf = gdf.reset_index(drop=True)

    _c = {col: _get_col(gdf, col) for col in [
        "access", "amenity", "barrier", "bridge", "building", "covered",
        "emergency", "geological", "highway", "historic", "intermittent",
        "landuse", "leisure", "man_made", "military", "natural", "parking",
        "place", "power", "railway", "surface", "tracktype", "tunnel",
        "water", "waterway", "wetland", "aerialway", "trail_visibility",
    ]} if gdf is not None and not gdf.empty else {}

    def c(col):
        return _c.get(col, pd.Series(dtype=str))

    if gdf is not None and not gdf.empty:
        geom_type = gdf.geometry.geom_type
        gdf_pts       = gdf[geom_type == "Point"].copy()
        gdf_lines     = gdf[geom_type.isin(["LineString", "MultiLineString"])].copy()
        gdf_polys     = gdf[geom_type.isin(["Polygon", "MultiPolygon"])].copy()
        gdf_centroids = gdf.copy()
        gdf_centroids["geometry"] = gdf_centroids.geometry.centroid
    else:
        gdf_pts = gdf_lines = gdf_polys = gdf_centroids = gpd.GeoDataFrame()

    def zab(key):
        gdf_z = zabaged_gdfs.get(key)
        if gdf_z is None or gdf_z.empty:
            return None
        return gdf_z

    def isom(key):
        gdf_i = isom_gdfs.get(key)
        if gdf_i is None or gdf_i.empty:
            return None
        return gdf_i

    def zab_in(*keys):
        return any(zab(k) is not None for k in keys)

    # Sprint (ISSprOM, do 1:5000): z OSM se skládá skutečný půdorys —
    # zpevněné plochy ze šířek silnic a chodníků, ploty, 520 apod. (sprint_osm.py).
    # Pro tyhle symboly má ve sprintu OSM přednost před ZABAGED (ISOM vrstvy
    # od uživatele mají přednost pořád). Když sestavení selže, kreslí se
    # postaru (lesní logika), sprint = None.
    sprint = None
    if scale is not None and scale <= SPRINT_MAX_SCALE and gdf is not None and not gdf.empty:
        try:
            sprint = build_sprint_layers(gdf, extent=extent)
        except Exception as e:
            print(f"[vector_layers] Sprintové OSM vrstvy selhaly, kreslím postaru: {e}")
            sprint = None

    def spr(key):
        if sprint is None:
            return None
        g = sprint.get(key)
        return g if g is not None and not g.empty else None

    def _cut_passages(bgdf):
        """Ve sprintu vyřízne z budov průchody/průjezdy (kreslí se jako 522).
        Mimo sprint vrací vstup beze změny."""
        pas = spr("passage")
        if pas is None or bgdf is None or bgdf.empty:
            return bgdf
        try:
            cut = bgdf.geometry.difference(pas.geometry.union_all())
            res = gpd.GeoDataFrame(geometry=cut, crs=bgdf.crs).explode(index_parts=False)
            res = res[~res.geometry.is_empty & (res.geometry.geom_type == "Polygon")]
            return res.reset_index(drop=True)
        except Exception as e:
            print(f"[vector_layers] Průchody budovou: {e}")
            return bgdf

    # ----------------------------------------------------------------
    # TERRAIN
    # ----------------------------------------------------------------
    if _section("contours"):
        # 104 - Zemní sráz
        cgdf = isom("104")
        if cgdf is not None:
            pm("sym104", 21, None, cgdf, to_mask=False)
        elif zab("StupenSraz") is not None:
            pm("sym104", 21, None, zab("StupenSraz"), to_mask=False)
        else:
            pm("sym104", 21, c("man_made") == "embankment", gdf_lines)

        # 105 - Zemní val
        cgdf = isom("105")
        if cgdf is not None:
            pm("sym105-1a", 21, None, cgdf, to_mask=False)
            pm("sym105-1b", 21, None, cgdf, to_mask=False)
        elif zab("HradbaValBastaOpevneni") is not None:
            pm("sym105-1a", 30, None, zab("HradbaValBastaOpevneni"), to_mask=False)
            pm("sym105-1b", 30, None, zab("HradbaValBastaOpevneni"), to_mask=False)

        # 107 - Rokle / výmol
        cgdf = isom("107")
        if cgdf is not None:
            pm("sym107", 20, None, cgdf, to_mask=False)
        elif zab("RokleVymol") is not None:
            pm("sym107", 20, None, zab("RokleVymol"), to_mask=False)

        # 108, 109, 111, 112 - jen ISOM
        for code, sym, zo in [("108", "sym108", 21), ("109", "sym109", 21),
                               ("111", "sym111", 21), ("112", "sym112", 21)]:
            cgdf = isom(code)
            if cgdf is not None:
                pm(sym, zo, None, cgdf, to_mask=False)

    # ----------------------------------------------------------------
    # ROCKS
    # ----------------------------------------------------------------
    if _section("rocks"):
        # 203-1 - Jeskyně
        cgdf = isom("203.1")
        if cgdf is not None:
            pm("sym203-1", 56, None, cgdf, to_mask=False)
        if zab("VstupDoJeskyne") is not None:
            pm("sym203-1", 56, None, zab("VstupDoJeskyne"), to_mask=False)
        else:
            pm("sym203-1", 56,
               c("natural").isin(["cave_entrance"]) | (c("man_made") == "adit"),
               gdf_centroids)

        # 203-2
        cgdf = isom("203.2")
        if cgdf is not None:
            pm("sym203-2", 56, None, cgdf, to_mask=False)

        # 204 - Malý balvan
        cgdf = isom("204")
        if cgdf is not None:
            pm("sym204", 56, None, cgdf, to_mask=False)

        # 205 - Balvan
        cgdf = isom("205")
        if cgdf is not None:
            pm("sym205", 56, None, cgdf, to_mask=False)
        elif zab("OsamelyBalvanSkalaSkalniSuk") is not None:
            pm("sym205", 56, None, zab("OsamelyBalvanSkalaSkalniSuk"), to_mask=False)
        else:
            pm("sym205", 56,
               c("natural").isin(["stone", "rock"]) | (c("geological") == "glacial_erratic"),
               gdf_centroids)

        # 207 - Skupina balvanů
        cgdf = isom("207")
        if cgdf is not None:
            pm("sym207", 56, None, cgdf, to_mask=False)
        elif zab("SkupinaBalvanu_b") is not None:
            pm("sym207", 56, None, zab("SkupinaBalvanu_b"), to_mask=False)
        if cgdf is None and zab("SkupinaBalvanu_l") is not None:
            # liniová skupina → bodové značky po 25 m, nejmíň jedna uprostřed
            pts = []
            for line in zab("SkupinaBalvanu_l").geometry.explode(index_parts=False):
                n = max(1, int(line.length // 25))
                pts += [line.interpolate((k + 0.5) / n, normalized=True) for k in range(n)]
            pm("sym207", 56, None, gpd.GeoDataFrame(geometry=pts, crs=current_crs), to_mask=False)

        # 208, 209
        for code, sym in [("208", "sym208"), ("209", "sym209")]:
            cgdf = isom(code)
            if cgdf is not None:
                pm(sym, 18, None, cgdf, to_mask=False)

        # 210 - Suťoviště
        cgdf = isom("210")
        if cgdf is not None:
            pm("sym210", 18, None, cgdf, to_mask=False)
        else:
            pm("sym210", 18, c("natural") == "blockfield", gdf_polys)

        # 211, 212 (hustší suť) — ISSprOM je nemá, tam se kreslí jako 210
        for code in ["211", "212"]:
            cgdf = isom(code)
            if cgdf is not None:
                sym = f"sym{code}" if sym_library.has(f"sym{code}") else "sym210"
                pm(sym, 18, None, cgdf, to_mask=False)

        # 213 - Písek
        cgdf = isom("213")
        if cgdf is not None:
            pm("sym213", 15, None, cgdf, to_mask=False)
        else:
            pm("sym213", 15, c("natural").isin(["sand", "dune"]), gdf_polys)
            # sprint: písková hřiště a pískoviště (surface=sand)
            pm("sym213", 15, None, spr("sand"), to_mask=False)

        # 215 - Příkop
        cgdf = isom("215")
        mask_ditch = (c("barrier") == "ditch") | (c("military") == "trench")
        if cgdf is not None:
            pm("sym215a", 21, None, cgdf, to_mask=False)
            pm("sym215b", 21, None, cgdf, to_mask=False)
        else:
            pm("sym215a", 21, mask_ditch, gdf_lines)
            pm("sym215b", 21, mask_ditch, gdf_lines)

    # ----------------------------------------------------------------
    # WATER
    # ----------------------------------------------------------------
    if _section("water"):
        # 301 - Vodní plocha
        cgdf = isom("301")
        if cgdf is not None:
            pm("sym301", 52, None, cgdf, to_mask=False)
        elif zab_in("VodniPlocha", "PozemniNadrz"):
            for zk in ["VodniPlocha", "PozemniNadrz"]:
                if zab(zk) is not None:
                    pm("sym301", 52, None, zab(zk), to_mask=False)
        else:
            pm("sym301", 52,
               c("natural").isin(["lake", "water", "canal"]) |
               c("water").isin(["lake", "river", "basin", "bay", "reservoir"]) |
               (c("landuse") == "basin") | (c("leisure") == "swimming_pool") | (c("place") == "sea"),
               gdf_polys)
        if cgdf is None:
            # sprint: fontány zakreslené jako plocha = nepřekonatelná voda
            pm("sym301", 52, None, spr("water"), to_mask=False)

        # 302 - Mělká voda
        cgdf = isom("302")
        if cgdf is not None:
            pm("sym302", 27, None, cgdf, to_mask=False)
        else:
            pm("sym302", 27, c("water") == "stream", gdf_polys)

        # 303
        cgdf = isom("303")
        if cgdf is not None:
            pm("sym303", 27, None, cgdf, to_mask=False)

        # 304 - Řeka
        cgdf = isom("304")
        if cgdf is not None:
            pm("sym304", 26, None, cgdf, to_mask=False)
        elif zab("VodniTok") is not None:
            mask = (_get_col(zab("VodniTok"), "typtoku_p").isin(["povrchový splavný"]) &
                    _get_col(zab("VodniTok"), "vydattok_p").isin(["stálý"]))
            pm("sym304", 26, mask, zab("VodniTok"))
        else:
            pm("sym304", 26,
               (c("waterway").isin(["river", "canal"])) &
               (~c("tunnel").isin(["culvert", "yes", "pipe", "covered", "cave"])) &
               (~c("intermittent").isin(["yes", "dry"])),
               gdf_lines)

        # 305 - Potok
        cgdf = isom("305")
        if cgdf is not None:
            pm("sym305", 26, None, cgdf, to_mask=False)
        elif zab("VodniTok") is not None:
            mask = (_get_col(zab("VodniTok"), "typtoku_p").isin(["povrchový nesplavný"]) &
                    _get_col(zab("VodniTok"), "vydattok_p").isin(["stálý"]))
            pm("sym305", 26, mask, zab("VodniTok"))
        else:
            pm("sym305", 26,
               (c("waterway").isin(["stream", "ditch"])) &
               (~c("tunnel").isin(["culvert", "yes", "pipe", "covered", "cave"])) &
               (~c("intermittent").isin(["yes", "dry"])),
               gdf_lines)

        # 306 - Občasný tok
        cgdf = isom("306")
        if cgdf is not None:
            pm("sym306", 26, None, cgdf, to_mask=False)
        elif zab("VodniTok") is not None:
            mask = (_get_col(zab("VodniTok"), "typtoku_p").isin(["povrchový splavný", "povrchový nesplavný"]) &
                    _get_col(zab("VodniTok"), "vydattok_p").isin(["občasný"]))
            pm("sym306", 26, mask, zab("VodniTok"))
        else:
            pm("sym306", 26,
               ((c("waterway") == "drain") |
                (c("waterway").isin(["stream", "ditch"]) & c("intermittent").isin(["yes", "dry"]))) &
               (~c("tunnel").isin(["culvert", "yes", "pipe", "covered", "cave"])),
               gdf_lines)

        # 307 - Neprůchodná bažina
        cgdf = isom("307")
        if cgdf is not None:
            pm("sym307", 25, None, cgdf, to_mask=False)
        elif zab("Raseliniste") is not None:
            pm("sym307", 25, None, zab("Raseliniste"), to_mask=False)
        else:
            pm("sym307", 25, c("wetland") == "reedbed", gdf_polys)

        # 308 - Bažina
        cgdf = isom("308")
        if cgdf is not None:
            pm("sym308", 25, None, cgdf, to_mask=False)
        elif zab("BazinaMocal") is not None:
            pm("sym308", 25, None, zab("BazinaMocal"), to_mask=False)
        else:
            pm("sym308", 25,
               (c("natural") == "wetland") & (~c("wetland").isin(["marsh", "wet_meadow", "reedbed"])),
               gdf_polys)

        # 309
        cgdf = isom("309")
        if cgdf is not None:
            pm("sym309", 25, None, cgdf, to_mask=False)

        # 310 - Nezřetelná bažina
        cgdf = isom("310")
        if cgdf is not None:
            pm("sym310", 25, None, cgdf, to_mask=False)
        else:
            pm("sym310", 25,
               (c("wetland") == "marsh") | (c("water") == "wet_meadow"),
               gdf_polys)

        # 311 - Studna / nádrž
        cgdf = isom("311")
        if cgdf is not None:
            pm("sym311", 52, None, cgdf, to_mask=False)
        else:
            # ve sprintu jen body — plošné fontány jsou už 301 (viz výše)
            pm("sym311", 52,
               (c("man_made") == "water_well") | (c("amenity") == "fountain") |
               (c("natural") == "geyser"),
               gdf_pts if sprint is not None else gdf_centroids)

        # 312 - Pramen
        cgdf = isom("312")
        if cgdf is not None:
            pm("sym312", 52, None, cgdf, to_mask=False)
        elif zab("ZdrojPodzemnichVod") is not None:
            pm("sym312", 52, None, zab("ZdrojPodzemnichVod"), to_mask=False)
        else:
            pm("sym312", 52,
               (c("natural") == "spring") & (c("covered") != "yes"),
               gdf_centroids)

        # 313 - Výrazný vodní objekt
        cgdf = isom("313")
        if cgdf is not None:
            pm("sym313", 52, None, cgdf, to_mask=False)

    # ----------------------------------------------------------------
    # VEGETATION
    # ----------------------------------------------------------------
    if _section("vegetation"):
        # 401 - Otevřený prostor
        cgdf = isom("401")
        if cgdf is not None:
            pm("sym401", 1.0, None, cgdf, to_mask=False)
        elif sprint is not None:
            # tráva, parky, veřejné zahrady, travnatá hřiště, nezpevněná parkoviště
            pm("sym401", 1.0, None, spr("open"), to_mask=False)
        elif zab("TrvalyTravniPorost") is not None:
            pm("sym401", 1.0, None, zab("TrvalyTravniPorost"), to_mask=False)
        else:
            pm("sym401", 1.0,
               c("landuse").isin(["grassland", "grass", "meadow"]) |
               c("natural").isin(["grassland", "fell", "heath"]),
               gdf_polys)

        # 402 - Park
        cgdf = isom("402")
        if cgdf is not None:
            pm("sym402", 1.0, None, cgdf, to_mask=False)
        elif sprint is not None:
            pass  # ve sprintu je park 401, stromy dodá LiDAR (405) a 417
        elif zab("OkrasnaZahradaPark") is not None:
            pm("sym402", 1.0, None, zab("OkrasnaZahradaPark"), to_mask=False)
        else:
            pm("sym402", 1.0, c("leisure") == "park", gdf_polys)

        # 403, 404 - jen ISOM
        for code, sym in [("403", "sym403"), ("404", "sym404")]:
            cgdf = isom(code)
            if cgdf is not None:
                pm(sym, 1.0, None, cgdf, to_mask=False)

        # sprint: vřesoviště/brownfieldy 403, les 405 (bílá přes park), křoviny 408,
        # živé ploty 410 — pod vegetací z LiDARu (1.0–1.5), ta má přednost
        if sprint is not None:
            for code, sym, key, zo in [("403", "sym403", "rough_open", 1.01),
                                       ("405", "sym405", "forest", 1.02),
                                       ("408", "sym408", "veg_walk", 1.03)]:
                if isom(code) is None:
                    pm(sym, zo, None, spr(key), to_mask=False)
            if isom("410") is None:
                # živý plot jako plocha nad zpevněnou plochou (1.56)
                pm("sym410", 1.58, None, spr("hedge_area"), to_mask=False)
                pm("sym410l", 50, None, spr("hedge"), to_mask=False)

        # 408 - Živý plot / alej
        cgdf = isom("408")
        if cgdf is not None:
            pm("sym408l", 19, None, cgdf, to_mask=False)
        elif zab("LiniovaVegetace") is not None:
            mask = _get_col(zab("LiniovaVegetace"), "typveg_p").isin(["živý plot"])
            pm("sym408l", 19, mask, zab("LiniovaVegetace"))
        else:
            pm("sym408l", 19, c("natural") == "tree_row", gdf_polys)

        # 412 - Orná půda
        cgdf = isom("412")
        if cgdf is not None:
            pm("sym412a", 1.9, None, cgdf, to_mask=False)
            pm("sym412b", 15, None, cgdf, to_mask=False)
        elif zab("OrnaPudaAOstatniDaleNespecifikovanePlochy") is not None:
            mask = _get_col(zab("OrnaPudaAOstatniDaleNespecifikovanePlochy"), "typ_pudy_p").isin(["orná půda"])
            pm("sym412a", 1.9, mask, zab("OrnaPudaAOstatniDaleNespecifikovanePlochy"))
            pm("sym412b", 15, mask, zab("OrnaPudaAOstatniDaleNespecifikovanePlochy"))
        else:
            pm("sym412a", 1.9, c("landuse") == "farmland", gdf_polys)
            pm("sym412b", 15, c("landuse") == "farmland", gdf_polys)

        # 413 - Sad
        cgdf = isom("413")
        if cgdf is not None:
            pm("sym413", 1.9, None, cgdf, to_mask=False)
        else:
            pm("sym413", 1.9, c("landuse") == "orchard", gdf_polys)

        # 414 - Vinice / Chmelnice
        cgdf = isom("414")
        if cgdf is not None:
            pm("sym414", 1.9, None, cgdf, to_mask=False)
        elif zab_in("Vinice", "Chmelnice"):
            for zk in ["Vinice", "Chmelnice"]:
                if zab(zk) is not None:
                    pm("sym414", 1.9, None, zab(zk), to_mask=False)
        else:
            pm("sym414", 1.9, c("landuse").isin(["plant_nursery", "vineyard"]), gdf_polys)

        # 415 - Hranice kultivace
        cgdf = isom("415")
        if cgdf is not None:
            pm("sym216l", 15, None, cgdf, to_mask=False)

        # 416 - Hranice vegetace
        cgdf = isom("416")
        if cgdf is not None:
            pm("sym416p", 1.8, None, cgdf, to_mask=False)
        elif zab("LesniPudaSeStromyKategorizovana") is not None:
            mask = (_get_col(zab("LesniPudaSeStromyKategorizovana"), "druh_k").isin(["J"]) &
                    _get_col(zab("LesniPudaSeStromyKategorizovana"), "vyska_k").isin(["3"]))
            pm("sym416p", 1.8, mask, zab("LesniPudaSeStromyKategorizovana"))

        # 417 - Výrazný strom
        cgdf = isom("417")
        if cgdf is not None:
            pm("sym417a", 54, None, cgdf, to_mask=False)
            pm("sym417b", 54, None, cgdf, to_mask=False)
        elif zab("VyznamnyNeboOsamelyStromLesik") is not None:
            pm("sym417a", 54, None, zab("VyznamnyNeboOsamelyStromLesik"), to_mask=False)
            pm("sym417b", 54, None, zab("VyznamnyNeboOsamelyStromLesik"), to_mask=False)
        else:
            pm("sym417a", 54, c("natural") == "tree", gdf_centroids)
            pm("sym417b", 55, c("natural") == "tree", gdf_centroids)
            # sprint: stromořadí (natural=tree_row je linie) rozložené na stromy
            pm("sym417a", 54, None, spr("tree_pts"), to_mask=False)
            pm("sym417b", 55, None, spr("tree_pts"), to_mask=False)

        # 418 - Výrazný keř
        cgdf = isom("418")
        if cgdf is not None:
            pm("sym418a", 54, None, cgdf, to_mask=False)
            pm("sym418b", 54, None, cgdf, to_mask=False)
        else:
            pm("sym418a", 54, c("natural") == "shrub", gdf_centroids)
            pm("sym418b", 55, c("natural") == "shrub", gdf_centroids)

        # 419 - Výrazný vegetační objekt
        cgdf = isom("419")
        for sym, z in [("sym419mask", 54), ("sym419", 55)]:
            if cgdf is not None:
                pm(sym, z, None, cgdf, to_mask=False)
            else:
                pm(sym, z, c("natural") == "tree_stump", gdf_centroids)

    # ----------------------------------------------------------------
    # ROADS
    # ----------------------------------------------------------------
    if _section("roads"):
        # 501 - Parkoviště
        cgdf = isom("501")
        if cgdf is not None:
            pm("sym501", 49, None, cgdf, to_mask=False)
        elif sprint is not None:
            # Půdorys zpevněných ploch nad LiDAR vegetací (1.0–1.5) a ortofotem
            # (1.55), pod 520 (1.6) a budovami. Mosty zvlášť nad vodou (52).
            pm("sym501", 1.56, None, spr("paved"), to_mask=False)
            pm("sym501", 60, None, spr("paved_bridge"), to_mask=False)
            pm("sym512-1", 61, None, spr("bridge_edge"), to_mask=False)
            pm("sym501-1", 46, None, spr("kerb"), to_mask=False)
            # obrys zpevněných ploch — pod budovami (49), ať se kryje s jejich obrysem
            pm("sym501-1", 48, None, spr("paved_edge"), to_mask=False)
        elif zab_in("ParkovisteOdpocivka", "ArealUceloveZastavby"):
            if zab("ParkovisteOdpocivka") is not None:
                pm("sym501", 49, None, zab("ParkovisteOdpocivka"), to_mask=False)
            if zab("ArealUceloveZastavby") is not None:
                mask = _get_col(zab("ArealUceloveZastavby"), "typzast_k").isin(["408"])
                pm("sym501", 49, mask, zab("ArealUceloveZastavby"))
        else:
            mask_501 = (c("amenity") == "parking") | (c("place") == "square") | c("highway").isin(["pedestrian", "footway"]) | (c("man_made") == "bridge")
            pm("sym501", 49, mask_501, gdf_polys)
            # DOPLNĚNO: stejné tagy jako výše, ale pro LineString geometrii
            # (OSM footway/pedestrian/parking/bridge často není uzavřený
            # polygon) - gdf_polys tohle nikdy nezachytí, proto samostatně
            # z gdf_lines, přes liniový ekvivalent sym501l.
            pm("sym501l", 49, mask_501, gdf_lines)

        # 502D - Dálnice
        cgdf = isom("502D")
        mask_motorway = (c("highway").isin(["motorway", "trunk"]) &
                         ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                         (c("bridge") != "yes") & (c("access") != "private"))
        for sym, z in [("sym502Da", 45), ("sym502Db", 47), ("sym502Dc", 48)]:
            if cgdf is not None:
                pm(sym, z, None, cgdf, to_mask=False)
            elif sprint is not None:
                pass  # sprint: silnice jsou v půdorysu 501
            elif zab("SilniceDalnice") is not None:
                mask = _get_col(zab("SilniceDalnice"), "typsil_k").isin(["D1", "D2", "M"])
                pm(sym, z, mask, zab("SilniceDalnice"))
            else:
                pm(sym, z, mask_motorway, gdf_lines)

        # 502 - Hlavní silnice
        cgdf = isom("502")
        mask_road = (c("highway").isin(["highway_link", "trunk_link", "primary", "primary_link",
                                          "secondary", "secondary_link", "residential", "tertiary",
                                          "living_street"]) &
                     ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                     (c("bridge") != "yes") & (c("access") != "private"))
        for sym, z in [("sym502a", 45), ("sym502b", 47)]:
            if cgdf is not None:
                pm(sym, z, None, cgdf, to_mask=False)
            elif sprint is not None:
                pass  # sprint: silnice jsou v půdorysu 501
            elif zab_in("SilniceDalnice", "Ulice", "SilniceVeVastavbe"):
                if zab("SilniceDalnice") is not None:
                    mask = ~_get_col(zab("SilniceDalnice"), "typsil_k").isin(["D1", "D2", "M"])
                    pm(sym, z, mask, zab("SilniceDalnice"))
                if zab("Ulice") is not None:
                    mask = _get_col(zab("Ulice"), "typulice_k").isin(["026", "926"])
                    pm(sym, z, mask, zab("Ulice"))
                if zab("SilniceVeVastavbe") is not None:
                    pm(sym, z, None, zab("SilniceVeVastavbe"), to_mask=False)
            else:
                pm(sym, z, mask_road, gdf_lines)

        # 503 - Silnice / zpevněná cesta
        cgdf = isom("503")
        mask_service = (c("highway").isin(["tertiary_link", "service", "residential", "living_street"]) | c("highway").isin(["track", "road", "cycleway", "unclassified"]) &
                        (c("surface").isin(["concrete", "asphalt"])) | (c("tracktype") == "grade1") &
                        ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                        (c("bridge") != "yes") & (c("access") != "private"))
        if cgdf is not None:
            pm("sym503", 45, None, cgdf, to_mask=False)
        elif sprint is not None:
            pass  # sprint: zpevněné cesty jsou v půdorysu 501
        elif zab_in("SilniceNeevidovana", "Cesta", "LyzarskyMustek"):
            if zab("SilniceNeevidovana") is not None:
                pm("sym503", 45, None, zab("SilniceNeevidovana"), to_mask=False)
            if zab("Cesta") is not None:
                mask = (_get_col(zab("Cesta"), "povrch_p").isin(
                    ["zpevněný (panel, dlažba)", "zpevněný (asfalt, beton)"]) &
                        _get_col(zab("Cesta"), "typcesty_p").isin(["cesta udržovaná"]))
                pm("sym503", 45, mask, zab("Cesta"))
            if zab("LyzarskyMustek") is not None:
                pm("sym503", 46, None, zab("LyzarskyMustek"), to_mask=False)
        else:
            pm("sym503", 45, mask_service, gdf_lines)

        # 504 - Vozová cesta
        cgdf = isom("504")
        mask_track = (c("highway").isin(["cycleway", "unclassified",]) &
                      (~c("surface").isin(["concrete", "asphalt"])) & (c("tracktype") != "grade1") &
                      ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                      (c("bridge") != "yes") & (c("access") != "private"))
        if cgdf is not None:
            pm("sym504", 45, None, cgdf, to_mask=False)
        elif sprint is not None:
            # sprint: nezpevněná vozová cesta = 505.2 (stopa 2 m)
            pm("sym505-2", 45, None, spr("track"), to_mask=False)
            pm_border("sym505b", 45.5, None, spr("track"), border_offset_m("sym505-2"), to_mask=False)
        elif zab("Cesta") is not None:
            mask = (_get_col(zab("Cesta"), "povrch_p").isin([
                "zpevněný (nosný terén, štěrk, kalený povrch)",
                "nedostatečně zpevněný (tráva, hlína, písek, kamení)", "neurčeno", "NULL"]) &
                    _get_col(zab("Cesta"), "typcesty_p").isin(["cesta udržovaná"]))
            pm("sym504", 45, mask, zab("Cesta"))
        else:
            pm("sym504", 45, mask_track, gdf_lines)

        # 505 - Pěší cesta
        cgdf = isom("505")
        # OPRAVENO: "footway" chybělo úplně - OSM linie s highway=footway se
        # tak nikdy nedostaly do žádné masky pro linie (byly jen v masce pro
        # 501, ale ta se aplikuje na gdf_polys, takže běžná linie footway
        # tam nikdy nespadla) -> pěší cesty se vůbec nevykreslovaly.
        mask_footway = (c("highway").isin(["road", "bridleway", "footway", "track"]) |
                        ((c("highway") == "cycleway") & (~c("surface").isin(["concrete", "asphalt"])) &
                        (c("tracktype") != "grade1")) &
                        (c("bridge") != "yes") & (c("access") != "private"))
        # 505 = plná hnědá linie + černě čárkované okraje po stranách
        # (posunuté rovnoběžné linie, ne dash uvnitř jedné linie).
        offset_505_m = border_offset_m("sym505")
        if cgdf is not None:
            pm("sym505", 45, None, cgdf, to_mask=False)
            pm_border("sym505b", 45.5, None, cgdf, offset_505_m, to_mask=False)
        elif sprint is not None:
            # sprint: nezpevněné chodníky, cyklostezky a štěrkové cesty v parku
            pm("sym505", 45, None, spr("footpath"), to_mask=False)
            pm_border("sym505b", 45.5, None, spr("footpath"), offset_505_m, to_mask=False)
        elif zab_in("Ulice", "Cesta"):
            if zab("Ulice") is not None:
                mask = ~_get_col(zab("Ulice"), "typulice_k").isin(["925", "025"])
                pm("sym505", 45, mask, zab("Ulice"))
                pm_border("sym505b", 45.5, mask, zab("Ulice"), offset_505_m)
            if zab("Cesta") is not None:
                mask = _get_col(zab("Cesta"), "typcesty_p").isin(["cesta neudržovaná"])
                pm("sym505", 45, mask, zab("Cesta"))
                pm_border("sym505b", 45.5, mask, zab("Cesta"), offset_505_m)
        else:
            pm("sym505", 45, mask_footway, gdf_lines)
            pm_border("sym505b", 45.5, mask_footway, gdf_lines, offset_505_m)

        # 506 - Pěšina
        cgdf = isom("506")
        mask_path = ((c("highway") == "path") &
                     ~c("trail_visibility").isin(["low", "poor", "bad", "very_bad", "horrible", "no"]) &
                     (c("bridge") != "yes") & (c("access") != "private"))
        if cgdf is not None:
            pm("sym506", 45, None, cgdf, to_mask=False)
        elif sprint is not None:
            pm("sym506", 45, None, spr("path"), to_mask=False)
        elif zab("Pesina") is not None:
            pm("sym506", 45, None, zab("Pesina"), to_mask=False)
        else:
            pm("sym506", 45, mask_path, gdf_lines)

        # 507 - Nezřetelná pěšina
        cgdf = isom("507")
        if cgdf is not None:
            pm("sym507", 45, None, cgdf, to_mask=False)
        elif sprint is not None:
            pm("sym507", 45, None, spr("path_low"), to_mask=False)
        else:
            pm("sym507", 45,
               (c("highway") == "path") &
               c("trail_visibility").isin(["low", "poor", "bad", "very_bad", "horrible"]) &
               (c("bridge") != "yes"),
               gdf_lines)

        # 508 - Průsek
        cgdf = isom("508")
        if cgdf is not None:
            pm("sym508", 38, None, cgdf, to_mask=False)
        elif zab("LesniPrusek") is not None:
            pm("sym508", 38, None, zab("LesniPrusek"), to_mask=False)
        else:
            pm("sym508", 38, c("man_made") == "cutline", gdf_lines)

        # Mosty a lávky ve stylu ISOM (černé okraje) — ve sprintu jsou mosty
        # součástí půdorysu 501 (paved_bridge + hrany 512)
        if sprint is None:
            # Mosty - dálnice
            mask_bridge_double = (c("highway").isin(["motorway", "trunk"]) &
                                  ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                                  (c("bridge") == "yes") & (c("access") != "private"))
            for sym, z in zip(["sym502DBa", "sym502DBb", "sym502Da", "sym502Db", "sym502Dc"],
                              [65, 66, 67, 68, 69]):
                pm(sym, z, mask_bridge_double, gdf_lines)

            # Mosty - hlavní silnice
            mask_bridge_major = (c("highway").isin(["highway_link", "trunk_link", "primary", "primary_link",
                                                     "secondary", "secondary_link", "residential", "tertiary",
                                                     "living_street"]) &
                                 ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                                 (c("bridge") == "yes") & (c("access") != "private"))
            for sym, z in zip(["sym502Ba", "sym502Bb", "sym502a", "sym502b"], [65, 66, 67, 68]):
                pm(sym, z, mask_bridge_major, gdf_lines)

            # Mosty - vedlejší silnice
            mask_bridge_minor = (c("highway").isin(["tertiary_link", "service", "track", "road", "unclassified"]) &
                                 ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                                 (c("bridge") == "yes") & (c("access") != "private"))
            for sym, z in zip(["sym503Ba", "sym503Bb", "sym503"], [65, 66, 67]):
                pm(sym, z, mask_bridge_minor, gdf_lines)

            # Lávka
            if zab("Lavka") is not None:
                pm("sym503", 40, None, zab("Lavka"), to_mask=False)
            else:
                pm("sym503", 67,
                   c("highway").isin(["path", "cycleway", "footway", "bridleway"]) &
                   (c("bridge") == "yes") & (c("access") != "private"),
                   gdf_lines)

        # 509 - Železnice
        cgdf = isom("509")
        mask_railway = (c("railway").isin(["rail", "disused", "funicular", "narrow_gauge"]) &
                        ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                        (c("bridge") != "yes"))
        for sym, z in [("sym509a", 40), ("sym509b", 41)]:
            if cgdf is not None:
                pm(sym, z, None, cgdf, to_mask=False)
            elif zab_in("ZeleznicniTrat", "ZeleznicniVlecka"):
                for zk in ["ZeleznicniTrat", "ZeleznicniVlecka"]:
                    if zab(zk) is not None:
                        pm(sym, z, None, zab(zk), to_mask=False)
            else:
                pm(sym, z, mask_railway, gdf_lines)

        # Železniční most
        mask_bridge_railway = (c("railway").isin(["rail", "disused", "funicular", "narrow_gauge"]) &
                               ~c("tunnel").isin(["yes", "avalanche_protector", "building_passage"]) &
                               (c("bridge") == "yes"))
        for sym, z in zip(["sym509Ba", "sym509Bb", "sym509a", "sym509b"], [60, 61, 62, 63]):
            pm(sym, z, mask_bridge_railway, gdf_lines)

        # 509.2 - Tramvaj (sprint; v lesní mapě se nekreslí) — dvě tenké linky
        for sym, z in [("sym509-2", 41), ("sym509-2b", 41.5)]:
            if sym_library.has(sym):
                pm(sym, z, None, isom("509.2") if isom("509.2") is not None else spr("tram"),
                   to_mask=False)

    # ----------------------------------------------------------------
    # MAN MADE
    # ----------------------------------------------------------------
    if _section("man_made"):
        # 510 - El. vedení (nízké napětí / lanovky)
        cgdf = isom("510")
        if cgdf is not None:
            pm("sym510", 70, None, cgdf, to_mask=False)
        elif zab("ElektrickeVedeni") is not None:
            mask = ~_get_col(zab("ElektrickeVedeni"), "napeti").isin(["400", "110"])
            pm("sym510", 70, mask, zab("ElektrickeVedeni"))
        elif zab("LanovaDrahaLyzarskyVlek") is not None:
            pm("sym510", 70, None, zab("LanovaDrahaLyzarskyVlek"), to_mask=False)
        else:
            pm("sym510", 70,
               c("power").isin(["line", "minor_line"]) | c("aerialway").isin([
                   "cable_car", "gondola", "chair_lift", "drag_lift", "t-bar", "j-bar"]),
               gdf_lines)

        # 511 - VVN (vysoké napětí)
        if zab("ElektrickeVedeni") is not None:
            mask = _get_col(zab("ElektrickeVedeni"), "napeti").isin(["400", "110"])
            pm("sym510", 70, mask, zab("ElektrickeVedeni"))
        else:
            pm("sym510", 70, c("power").isin(["line"]), gdf_lines)

        # 513.1 - Zeď
        cgdf = isom("513.1")
        if cgdf is not None:
            pm("sym513-1a", 52, None, cgdf, to_mask=False)
            pm("sym513-1b", 52, None, cgdf, to_mask=False)
        elif sprint is not None:
            # nízké zdi (height < 1 m, wall=dry_stone) — mezery u bran
            pm("sym513-1a", 52, None, spr("wall_pass"), to_mask=False)
            pm("sym513-1b", 52, None, spr("wall_pass"), to_mask=False)
        elif zab_in("Zed", "NasupisteHraze"):
            for zk in ["Zed", "NasupisteHraze"]:
                if zab(zk) is not None:
                    pm("sym513-1a", 52, None, zab(zk), to_mask=False)
                    pm("sym513-1b", 52, None, zab(zk), to_mask=False)
        else:
            pm("sym513-1a", 52, c("barrier") == "wall", gdf_lines)

        # 515 - Nepřekonatelná zeď
        cgdf = isom("515")
        if cgdf is not None:
            pm("sym515a", 52, None, cgdf, to_mask=False)
            pm("sym515b", 52, None, cgdf, to_mask=False)
        elif sprint is not None:
            # ostatní zdi, opěrné zdi, hradby — mezery u bran
            pm("sym515a", 52, None, spr("wall_imp"), to_mask=False)
        elif zab("Zed") is not None:
            mask = _get_col(zab("Zed"), "typzed_p").isin(
                ["protihluková stěna", "zeď vodního díla", "zeď ostatní"])
            pm("sym515a", 52, mask, zab("Zed"))
            pm("sym515b", 52, mask, zab("Zed"))
        elif zab("HradbaValBastaOpevneni") is not None:
            pm("sym515a", 52, None, zab("HradbaValBastaOpevneni"), to_mask=False)
            pm("sym515b", 52, None, zab("HradbaValBastaOpevneni"), to_mask=False)
        else:
            mask = c("barrier").isin(["city_wall", "retaining_wall", "wall"])
            pm("sym515a", 52, mask, gdf_lines)
            pm("sym515b", 52, mask, gdf_lines)

        # 516 / 518 - Plot nebo zábradlí (překonatelný / nepřekonatelný),
        # 519 - Přelez. Jen sprint — v lesní mapě se ploty z OSM nekreslí.
        for code, sym, key in [("516", "sym516", "fence_pass"),
                               ("518", "sym518", "fence_imp"),
                               ("519", "sym519", "crossing")]:
            cgdf = isom(code)
            if cgdf is not None:
                pm(sym, 52, None, cgdf, to_mask=False)
            else:
                pm(sym, 52, None, spr(key), to_mask=False)

        # 520 - Privátní oblast
        if _section("private"):
            cgdf = isom("520")
            if cgdf is not None:
                pm("sym520", 1.5, None, cgdf, to_mask=False)
            elif sprint is not None:
                # access=private/no, záhony, staveniště, školky, zahrádkářské
                # kolonie + soukromé zahrady u rodinných domů. Nad zpevněnou
                # plochou (soukromé parkoviště/příjezd je taky 520).
                pm("sym520", 1.6, None, spr("forbidden"), to_mask=False)
            else:
                garden_layers =["Hrbitov", "Letiste", "OvocnySadZahrada",
                                 "PovrchTezbaLom", "ArealUceloveZastavby", "Skladka"]
                found = False
                for gl in garden_layers:
                    if zab(gl) is not None:
                        pm("sym520", 1.5, None, zab(gl), to_mask=False)
                        found = True
                if not found:
                    pm("sym520", 1.5,
                       c("landuse").isin([
                           "residential", "allotments", "military", "commercial",
                           "construction", "industrial", "cemetery", "landfill", "quarry"
                       ]) | c("leisure").isin(["pitch", "sports_centre"]),
                       gdf_polys)

        # 521 - Budova
        if _section("buildings"):
            # Dotýkající se budovy se slučují do bloků (ISOM/ISSprOM 521)
            cgdf = isom("521")
            if cgdf is not None:
                pm("sym521", 49, None, _merge_touching(cgdf), to_mask=False)
            elif zab("BudovaJednotlivaNeboBlokBudov") is not None:
                pm("sym521", 49, None, _cut_passages(_merge_touching(zab("BudovaJednotlivaNeboBlokBudov"))),
                   to_mask=False)
            elif not gdf_polys.empty:
                if sprint is not None:
                    # bez přístřešků/carportů (→ 522) a podzemních budov
                    bmask = sprint_building_mask(gdf_polys)
                else:
                    bmask = (c("building").notna() & (c("building") != "") &
                             ~c("building").isin(["roof"])).reindex(gdf_polys.index).fillna(False)
                # zřícenina má vlastní znak 523 (přerušovaný obrys bez výplně)
                bmask = bmask & (c("building") != "ruins").reindex(gdf_polys.index).fillna(True)
                pm("sym521", 49, None, _cut_passages(_merge_touching(gdf_polys[bmask])), to_mask=False)

        # 522 - Zastřešení
        cgdf = isom("522")
        if cgdf is not None:
            pm("sym522", 36, None, cgdf, to_mask=False)
        elif sprint is not None and not gdf_polys.empty:
            # přístřešky, carporty, zastřešení + průchody/průjezdy budovou
            pm("sym522", 36, sprint_canopy_mask(gdf_polys), gdf_polys)
            pm("sym522", 49.5, None, spr("passage"), to_mask=False)
        else:
            pm("sym522", 36, c("building") == "roof", gdf_polys)

        # 523 - Zřícenina / Bunkr
        cgdf = isom("523")
        if cgdf is not None:
            pm("sym523", 35, None, cgdf, to_mask=False)
        elif zab("RozvalinaZricenina") is not None:
            pm("sym523", 35, None, zab("RozvalinaZricenina"), to_mask=False)
        elif zab("Bunkr") is not None:
            pm("sym523", 56, None, zab("Bunkr"), to_mask=False)
        else:
            pm("sym523", 35,
               (c("building") == "ruins") | (c("historic") == "ruins") | (c("military") == "bunker"),
               gdf_polys)

        # 524 - Věž
        cgdf = isom("524")
        if cgdf is not None:
            pm("sym524a", 56, None, cgdf, to_mask=False)
            pm("sym524b", 56, None, cgdf, to_mask=False)
        else:
            tower_layers = ["Silo", "TezniVez", "TovarniKomin", "VetrnyMotor",
                            "VetrnyMlyn", "VodojemVezovy", "VezovitaStavba"]
            found = False
            for tl in tower_layers:
                if zab(tl) is not None:
                    pm("sym524a", 56, None, zab(tl), to_mask=False)
                    pm("sym524b", 56, None, zab(tl), to_mask=False)
                    found = True
            if not found:
                pm("sym524a", 56,
                   c("man_made").isin(["tower", "water_tower", "communications_tower",
                                       "mast", "chimney", "crane"]) |
                   (c("building") == "clock_tower"),
                   gdf_pts)
                pm("sym524b", 56,
                   c("man_made").isin(["tower", "water_tower", "communications_tower",
                                       "mast", "chimney", "crane"]) |
                   (c("building") == "clock_tower"),
                   gdf_pts)

        # 525 - Malá věž / Posed
        cgdf = isom("525")
        if cgdf is not None:
            pm("sym525", 56, None, cgdf, to_mask=False)
        else:
            pm("sym525", 56, c("amenity") == "hunting_stand", gdf_pts)

        # 526 - Pomník
        cgdf = isom("526")
        if cgdf is not None:
            pm("sym526a", 56, None, cgdf, to_mask=False)
            pm("sym526b", 56, None, cgdf, to_mask=False)
        elif zab("MohylaPomnikNahrobek") is not None:
            pm("sym526a", 56, None, zab("MohylaPomnikNahrobek"), to_mask=False)
            pm("sym526b", 56, None, zab("MohylaPomnikNahrobek"), to_mask=False)
        else:
            pm("sym526a", 56,
               c("historic").isin(["boundary_stone", "memorial", "wayside_cross"]) |
               c("man_made").isin(["cross", "survey_point", "obelisk"]),
               gdf_centroids)
            pm("sym526b", 56,
               c("historic").isin(["boundary_stone", "memorial", "wayside_cross"]) |
               c("man_made").isin(["cross", "survey_point", "obelisk"]),
               gdf_centroids)

        # 531 - Výrazný umělý objekt / Kříž
        cgdf = isom("531")
        if cgdf is not None:
            pm("sym531", 56, None, cgdf, to_mask=False)
        elif zab("KrizSloupKulturnihoVyznamu") is not None:
            pm("sym531", 56, None, zab("KrizSloupKulturnihoVyznamu"), to_mask=False)
        else: 
            pm("sym531", 56, c("man_made").isin(["insect_hotel", "street_cabinet"]), gdf_centroids)

        # 532 - Schody
        cgdf = isom("532")
        if cgdf is not None:
            for sym, z in [("sym532a", 49), ("sym532b", 50), ("sym532c", 51)]:
                pm(sym, z, None, cgdf, to_mask=False)
        else:
            for sym, z in [("sym532a", 49), ("sym532b", 50), ("sym532c", 51)]:
                pm(sym, z, c("highway") == "steps", gdf_lines)
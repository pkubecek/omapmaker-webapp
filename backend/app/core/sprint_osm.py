"""
sprint_osm.py — odvozené vrstvy pro sprintový klíč (ISSprOM 2019-2, 1:4000) z OSM.

Lesní logika ve vector_layers.py bere OSM prvky 1:1 (silnice = linie se
šířkou symbolu, landuse=residential = 520 ...). Pro sprint to nestačí:
ISSprOM kreslí reálný půdorys, takže tady se z OSM skládají:

  paved / paved_bridge   501 — silnice a cesty obalené skutečnou šířkou
                         (width / lanes / výchozí podle třídy) + chodníky
                         z tagů sidewalk=* + plochy (area:highway, náměstí,
                         parkoviště, nástupiště, pěší zóny, hřiště s tvrdým
                         povrchem); mosty zvlášť, aby ležely nad vodou
  bridge_edge            512 — boční hrany mostů (bez konců u nájezdů)
  kerb                   501.1 — obrubníky (barrier=kerb)
  track/footpath/path/path_low   505.2 / 505.1 / 506 / 507 — nezpevněné cesty
  fence_imp / fence_pass 518 / 516 — ploty a zábradlí (výška, fence_type)
  wall_imp / wall_pass   515 / 513.1 — zdi (výška, wall=dry_stone)
  hedge / hedge_area     410.1 / 410 — živé ploty
  crossing               519 — přelezy (stile)
  forbidden              520 — access=private/no, záhony, staveniště, školky,
                         zahrádky + heuristika soukromých zahrad u rodinných domů
  open/rough_open/forest/veg_walk/sand/water   401/403/405/408/213/301
  tree_pts               417 — stromořadí (natural=tree_row) rozložené na body
  passage                522 — průchody/průjezdy budovou (tunnel=building_passage)
  tram                   509.2 — tramvajové koleje

Brány (barrier=gate, entrance, ...) bez access=private/no udělají v plotech
a zdech mezeru ~1.5 m.

Všechny výpočty jsou v metrech — vstupní gdf musí být v projekčním CRS.
Nikdy nevyhazuje: chyba v jedné vrstvě znamená jen None pro tu vrstvu.
"""
import re

import numpy as np
import pandas as pd
import geopandas as gpd
import shapely
from shapely.geometry import Point

# Sprintová pravidla se použijí pro tiskové měřítko do 1:5000 (ISSprOM)
SPRINT_MAX_SCALE = 5000

PAVED_SURFACES = {
    "paved", "asphalt", "chipseal", "concrete", "concrete:plates", "concrete:lanes",
    "paving_stones", "paving_stones:lanes", "sett", "cobblestone", "unhewn_cobblestone",
    "bricks", "metal", "metal_grid", "wood", "tartan", "acrylic", "rubber",
    "grass_paver", "stone", "plastic",
}
UNPAVED_SURFACES = {
    "unpaved", "compacted", "fine_gravel", "gravel", "pebblestone", "rock", "ground",
    "dirt", "earth", "grass", "mud", "sand", "woodchips", "shells", "artificial_turf",
    "clay", "snow", "ice", "salt",
}
# Nezpevněné povrchy "udržované cesty" — širší 505 místo pěšiny 506
WIDE_UNPAVED = {"compacted", "fine_gravel", "gravel", "pebblestone", "unpaved", "shells"}
GREEN_SURFACES = {"grass", "artificial_turf", "clay", "dirt", "ground", "earth"}

# Šířka vozovky v m, když OSM nemá width ani lanes
ROAD_WIDTH = {
    "motorway": 7.5, "trunk": 7.0, "primary": 7.0, "secondary": 6.5, "tertiary": 6.0,
    "motorway_link": 4.5, "trunk_link": 4.5, "primary_link": 4.5,
    "secondary_link": 4.0, "tertiary_link": 4.0,
    "unclassified": 5.0, "residential": 5.5, "living_street": 4.5, "road": 5.0,
    "busway": 3.5, "bus_guideway": 3.5, "service": 3.5,
    "pedestrian": 4.0, "footway": 2.0, "cycleway": 2.0, "path": 1.5,
    "bridleway": 2.0, "track": 3.0, "platform": 3.0,
}
SERVICE_WIDTH = {"parking_aisle": 5.0, "driveway": 2.8, "alley": 3.0,
                 "drive-through": 3.0, "emergency_access": 3.0}
FOOTWAY_WIDTH = {"sidewalk": 2.0, "crossing": 3.0, "access_aisle": 1.5, "traffic_island": 2.0}
# Třídy, kde dává smysl počet pruhů a chodníky podél vozovky
CARRIAGEWAY = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "motorway_link",
    "trunk_link", "primary_link", "secondary_link", "tertiary_link",
    "unclassified", "residential", "living_street", "road", "busway", "service",
}
DUAL_CARRIAGEWAY = {"motorway", "trunk"}   # u jednosměrek nezužovat
LANE_WIDTH = 3.0
ONEWAY_FACTOR = 0.6
SIDEWALK_WIDTH = 2.0
MIN_WIDTH, MAX_WIDTH = 1.0, 40.0

DEFAULT_UNPAVED_HW = {"path", "track", "bridleway"}
EXCLUDE_HW = {"steps", "proposed", "construction", "elevator", "corridor", "abandoned",
              "razed", "disused", "escape", "services", "rest_area", "bus_stop",
              "via_ferrata", "no", "emergency_bay", "traffic_signals", "crossing",
              "street_lamp", "turning_circle", "turning_loop", "stop", "give_way",
              "speed_camera", "milestone", "motorway_junction", "mini_roundabout"}
TUNNEL_EXCL = {"yes", "culvert", "building_passage", "avalanche_protector", "flooded"}
BRIDGE_VALUES = {"yes", "viaduct", "boardwalk", "cantilever", "movable", "aqueduct",
                 "covered", "trestle", "suspension", "simple_brunnel"}

HARD_SPORTS = {"tennis", "basketball", "handball", "volleyball", "multi", "skateboard",
               "netball", "futsal", "roller_skating", "table_tennis", "streetball",
               "padel", "badminton", "inline_hockey", "petanque", "boules"}

PASSABLE_FENCE_TYPES = {"rope", "chain", "pole", "split_rail", "electric", "wire",
                        "railing", "guard_rail", "bollard", "hedge_bank"}
PASSABLE_BARRIERS = {"guard_rail", "handrail", "cable_barrier", "rope", "chain",
                     "jersey_barrier", "railing"}
LOW_WALL_TYPES = {"dry_stone", "seawall"}
IMPASSABLE_WALLS = {"retaining_wall", "city_wall"}
# Výška, od které se plot / zeď bere jako nepřekonatelná (m)
IMPASSABLE_HEIGHT = 1.0
GATES = {"gate", "entrance", "kissing_gate", "swing_gate", "lift_gate", "sliding_gate",
         "wicket_gate", "hampshire_gate", "turnstile", "full-height_turnstile",
         "bump_gate", "horse_stile", "motorcycle_barrier"}
GATE_GAP_M = 1.5
CROSSING_BARRIERS = {"stile", "step_over", "horse_stile"}
NON_KERB = {"flush", "lowered", "no", "rolled"}

FORBIDDEN_LANDUSE = {"flowerbed", "construction", "military", "allotments", "landfill"}
FORBIDDEN_AMENITY = {"kindergarten", "prison"}
FORBIDDEN_MAN_MADE = {"wastewater_plant", "water_works", "works"}
FORBIDDEN_POWER = {"substation", "plant", "generator"}
PRIVATE_ACCESS = {"private", "no"}

OPEN_LANDUSE = {"grass", "meadow", "village_green", "recreation_ground"}
OPEN_LEISURE = {"park", "garden", "dog_park", "golf_course", "common", "miniature_golf"}
OPEN_NATURAL = {"grassland", "fell"}

# Soukromé zahrady: zbytky landuse=residential, které se dotýkají rodinného domu
HOUSE_TYPES = {"house", "detached", "semidetached_house", "bungalow", "villa",
               "farm", "cabin", "terrace", "static_caravan"}
HOUSE_YES_AREA = (40.0, 250.0)   # building=yes v tomhle rozsahu m² = nejspíš dům
GARDEN_MIN_AREA = 25.0
HOUSE_TOUCH_M = 2.0

TREE_ROW_SPACING = 8.0
TREE_ROW_MIN_DIST = 3.0
MIN_PIECE_M2 = 1.5

_NUM = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def _num(v):
    """'2.5', '2,5 m', '250 cm', "6'" → float v metrech; jinak None."""
    if v is None:
        return None
    if isinstance(v, (int, float, np.floating, np.integer)):
        f = float(v)
        return f if np.isfinite(f) else None
    s = str(v).strip().lower()
    if not s or s in ("nan", "none"):
        return None
    m = _NUM.search(s)
    if not m:
        return None
    x = float(m.group(0).replace(",", "."))
    if "cm" in s:
        x /= 100.0
    elif "'" in s or "ft" in s:
        x *= 0.3048
    return x


def _gdf(geoms, crs, min_area=None):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return None
    out = gpd.GeoDataFrame(geometry=geoms, crs=crs).explode(index_parts=False)
    out = out[~out.geometry.is_empty]
    if min_area is not None:
        out = out[out.geometry.area >= min_area]
    return out.reset_index(drop=True) if not out.empty else None


def _union(geoms):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return None
    try:
        return shapely.union_all(geoms)
    except Exception:
        return shapely.union_all([shapely.make_valid(g) for g in geoms])


def _polys_only(g):
    """Z výsledku překryvu nechá jen plochy (zahodí linie/body na hranách)."""
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return _union(parts)


def _lines_only(g):
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("LineString", "MultiLineString"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("LineString", "MultiLineString")]
    return _union(parts)


class _Tags:
    """Přístup ke sloupcům OSM gdf jako k řetězcům (chybějící = "")."""

    def __init__(self, gdf):
        self.gdf = gdf
        self._cache = {}

    def __call__(self, name):
        s = self._cache.get(name)
        if s is None:
            if name in self.gdf.columns:
                s = self.gdf[name].astype(object).where(self.gdf[name].notna(), "").astype(str)
                s = s.str.strip().replace({"nan": "", "None": ""})
            else:
                s = pd.Series([""] * len(self.gdf), index=self.gdf.index, dtype=object)
            self._cache[name] = s
        return s

    def num(self, name):
        return self(name).map(_num).astype(float)


def _surface_paved(surface, default):
    """True/False podle surface, `default` (bool Series) když povrch není uveden."""
    paved = surface.isin(PAVED_SURFACES)
    unpaved = surface.isin(UNPAVED_SURFACES)
    return paved | (default & ~unpaved)


def _sidewalk_sides(rec):
    sides = set()
    sw = rec.get("sidewalk", "")
    if sw in ("both", "yes"):
        sides = {"left", "right"}
    elif sw in ("left", "right"):
        sides = {sw}
    if rec.get("sidewalk:both", "") == "yes":
        sides |= {"left", "right"}
    for side in ("left", "right"):
        v = rec.get(f"sidewalk:{side}", "")
        if v == "yes":
            sides.add(side)
        elif v in ("no", "separate", "none"):
            sides.discard(side)
    return sides


def _road_width(rec):
    hw = rec.get("highway", "")
    w = _num(rec.get("width")) or _num(rec.get("est_width"))
    if w is not None and not (MIN_WIDTH <= w <= MAX_WIDTH):
        w = None
    if w is None and hw in CARRIAGEWAY:
        lanes = _num(rec.get("lanes"))
        if lanes and 0 < lanes <= 12:
            w = lanes * LANE_WIDTH
    if w is None:
        if hw == "service" and rec.get("service", "") in SERVICE_WIDTH:
            w = SERVICE_WIDTH[rec["service"]]
        elif hw == "footway" and rec.get("footway", "") in FOOTWAY_WIDTH:
            w = FOOTWAY_WIDTH[rec["footway"]]
        else:
            w = ROAD_WIDTH.get(hw, 3.0)
            if (hw in CARRIAGEWAY and hw not in DUAL_CARRIAGEWAY and
                    rec.get("oneway", "") in ("yes", "1", "-1", "true")):
                w *= ONEWAY_FACTOR
    return max(MIN_WIDTH, min(MAX_WIDTH, w))


def _road_geom(line, rec):
    """Půdorys vozovky (+ chodníky z tagů sidewalk=*)."""
    w = _road_width(rec)
    half = w / 2.0
    parts = [line.buffer(half, cap_style="round", join_style="round")]
    if rec.get("highway", "") in CARRIAGEWAY:
        sides = _sidewalk_sides(rec)
        if sides:
            sww = (_num(rec.get("sidewalk:width")) or _num(rec.get("sidewalk:both:width"))
                   or SIDEWALK_WIDTH)
            sww = max(0.5, min(6.0, sww))
            for side in sides:
                d = half + sww
                try:
                    parts.append(line.buffer(d if side == "left" else -d, single_sided=True,
                                             join_style="round"))
                except Exception:
                    continue
    return _union(parts), half


def _line_parts(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "MultiLineString":
        return list(g.geoms)
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return _line_parts(_lines_only(g.boundary))
    return [p for sub in getattr(g, "geoms", []) for p in _line_parts(sub)]


def build_sprint_layers(gdf, extent=None):
    """gdf: OSM GeoDataFrame v projekčním CRS (oříznutý na výřez mapy).
    extent: (minx, maxx, miny, maxy) výřezu — obrys zpevněných ploch se na
    hraně mapy nekreslí. Vrací dict {název vrstvy: GeoDataFrame | None}."""
    out = {}
    if gdf is None or gdf.empty:
        return out
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
    crs = gdf.crs
    t = _Tags(gdf)
    gt = gdf.geometry.geom_type
    is_pt = gt.isin(["Point", "MultiPoint"])
    is_line = gt.isin(["LineString", "MultiLineString"])
    is_poly = gt.isin(["Polygon", "MultiPolygon"])
    geoms = gdf.geometry

    hw, surface, building = t("highway"), t("surface"), t("building")
    tunnel, bridge, access = t("tunnel"), t("bridge"), t("access")
    amenity, leisure, landuse, natural = t("amenity"), t("leisure"), t("landuse"), t("natural")
    barrier, man_made, railway = t("barrier"), t("man_made"), t("railway")

    def run(name, fn):
        try:
            return fn()
        except Exception as e:
            print(f"[sprint_osm] {name}: {type(e).__name__}: {e}")
            return None

    # ---------------- budovy (masky pro odečítání) ----------------
    bld_mask = is_poly & building.ne("") & ~building.isin({"roof", "carport", "no"}) & \
        ~t("location").isin({"underground", "underwater"})
    buildings_u = run("budovy", lambda: _union(list(geoms[bld_mask])))
    water_mask = is_poly & (natural.isin({"water", "bay"}) | t("water").ne("") |
                            landuse.isin({"reservoir", "basin"}) |
                            t("waterway").isin({"riverbank", "dock"}) |
                            leisure.eq("swimming_pool") | amenity.eq("fountain"))
    water_u = run("voda", lambda: _union(list(geoms[water_mask])))

    # ---------------- 501 zpevněné plochy ----------------
    hw_line = is_line & hw.ne("") & ~hw.isin(EXCLUDE_HW) & ~tunnel.isin(TUNNEL_EXCL) & \
        t("indoor").ne("yes") & t("area").ne("yes")
    default_paved = ~hw.isin(DEFAULT_UNPAVED_HW) | (hw.eq("track") & t("tracktype").eq("grade1"))
    paved_line = hw_line & _surface_paved(surface, default_paved)
    platform_line = is_line & (railway.eq("platform") | t("public_transport").eq("platform")) & \
        hw.eq("")
    pier_line = is_line & man_made.eq("pier")

    rec_cols = ["highway", "width", "est_width", "lanes", "oneway", "service", "footway",
                "sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right",
                "sidewalk:width", "sidewalk:both:width"]

    def roads():
        normal, on_bridge, bridge_ends = [], [], []
        sel = paved_line | platform_line | pier_line
        idx = gdf.index[sel]
        cols = {c: t(c).loc[idx] for c in rec_cols}
        is_bridge = (bridge.isin(BRIDGE_VALUES) | man_made.eq("pier")).loc[idx]
        for i in idx:
            rec = {c: cols[c].at[i] for c in rec_cols}
            if not rec["highway"]:
                rec["highway"] = "platform"
            g = geoms.at[i]
            for line in _line_parts(g):
                poly, half = _road_geom(line, rec)
                if poly is None:
                    continue
                if is_bridge.at[i]:
                    on_bridge.append(poly)
                    for xy in (line.coords[0], line.coords[-1]):
                        bridge_ends.append(Point(xy).buffer(half + 1.0))
                else:
                    normal.append(poly)
        return normal, on_bridge, bridge_ends

    road_res = run("silnice", roads) or ([], [], [])
    normal_roads, bridge_roads, bridge_ends = road_res

    sport = t("sport")
    pitch_like = is_poly & leisure.isin({"pitch", "track", "playground"})
    pitch_hard = pitch_like & (surface.isin(PAVED_SURFACES) |
                               (surface.eq("") & ((leisure.eq("pitch") & sport.isin(HARD_SPORTS)) |
                                                  leisure.eq("track"))))
    pitch_sand = pitch_like & surface.eq("sand")
    pitch_open = pitch_like & ~pitch_hard & ~pitch_sand

    parking = is_poly & amenity.isin({"parking", "parking_space", "motorcycle_parking",
                                      "bicycle_parking", "marketplace", "fuel"}) & \
        ~t("parking").isin({"underground", "multi-storey", "rooftop"}) & building.eq("")
    area_poly = is_poly & building.eq("") & (
        t("area:highway").ne("") |
        (hw.ne("") & ~hw.isin(EXCLUDE_HW)) |
        t("place").eq("square") |
        railway.eq("platform") | t("public_transport").eq("platform") |
        parking)
    paved_poly = (area_poly & _surface_paved(surface, pd.Series(True, index=gdf.index))) | pitch_hard
    unpaved_area = area_poly & ~_surface_paved(surface, pd.Series(True, index=gdf.index)) & \
        ~surface.eq("sand")
    bridge_poly = is_poly & man_made.isin({"bridge", "pier"})

    def paved():
        u = _union(normal_roads + list(geoms[paved_poly & ~bridge_poly]))
        if u is None:
            return None
        u = u.buffer(0.3, join_style="mitre").buffer(-0.3, join_style="mitre")
        for cut in (buildings_u, water_u):
            if cut is not None:
                u = u.difference(cut)
        return _gdf([_polys_only(u)], crs, MIN_PIECE_M2)

    out["paved"] = run("paved", paved)

    def paved_bridge():
        u = _union(bridge_roads + list(geoms[bridge_poly]))
        if u is None:
            return None, None
        edges = _lines_only(u.boundary)
        ends = _union(bridge_ends)
        if edges is not None and ends is not None:
            edges = edges.difference(ends)
        return _gdf([_polys_only(u)], crs, MIN_PIECE_M2), _gdf([edges], crs)

    pb = run("mosty", paved_bridge) or (None, None)
    out["paved_bridge"], out["bridge_edge"] = pb

    # ---------------- průchody budovou → 522 ----------------
    def passage():
        if buildings_u is None:
            return None
        m = is_line & hw.ne("") & (tunnel.eq("building_passage") | t("covered").isin({"yes", "arcade"}))
        polys = []
        for i in gdf.index[m]:
            rec = {c: t(c).at[i] for c in rec_cols}
            half = _road_width(rec) / 2.0
            polys.append(geoms.at[i].buffer(max(half, 1.0), cap_style="flat"))
        u = _union(polys)
        if u is None:
            return None
        return _gdf([_polys_only(u.intersection(buildings_u))], crs, MIN_PIECE_M2)

    out["passage"] = run("pruchody", passage)

    # ---------------- nezpevněné cesty 505 / 506 / 507 ----------------
    unpaved_line = hw_line & ~paved_line
    vis_low = t("trail_visibility").isin({"low", "poor", "bad", "very_bad", "horrible", "no"})
    road_cls = hw.isin(CARRIAGEWAY | {"track"})
    foot_cls = hw.isin({"footway", "cycleway", "bridleway", "pedestrian"})
    out["track"] = run("track", lambda: _gdf(list(geoms[unpaved_line & road_cls]), crs))
    out["footpath"] = run("footpath", lambda: _gdf(list(geoms[
        unpaved_line & (foot_cls | (hw.eq("path") & surface.isin(WIDE_UNPAVED)))]), crs))
    narrow = unpaved_line & hw.eq("path") & ~surface.isin(WIDE_UNPAVED)
    out["path"] = run("path", lambda: _gdf(list(geoms[narrow & ~vis_low]), crs))
    out["path_low"] = run("path_low", lambda: _gdf(list(geoms[narrow & vis_low]), crs))

    # ---------------- bariéry ----------------
    gate_pts = is_pt & barrier.isin(GATES) & ~access.isin(PRIVATE_ACCESS) & t("locked").ne("yes")
    gaps = run("brany", lambda: _union([g.buffer(GATE_GAP_M / 2.0) for g in geoms[gate_pts]]))
    bar_geom = is_line | (is_poly & t("area").ne("yes"))
    height = t.num("height")

    def barrier_lines(mask, cut_gaps=True):
        parts = [p for g in geoms[mask & bar_geom] for p in _line_parts(g)]
        u = _union(parts)
        if u is None:
            return None
        if cut_gaps and gaps is not None:
            u = u.difference(gaps)
        return _gdf([_lines_only(u)], crs)

    low = height.notna() & (height < IMPASSABLE_HEIGHT)
    fence = barrier.isin({"fence", "wire_fence"})
    fence_pass = (fence & (low | t("fence_type").isin(PASSABLE_FENCE_TYPES))) | \
        barrier.isin(PASSABLE_BARRIERS)
    out["fence_pass"] = run("fence_pass", lambda: barrier_lines(fence_pass))
    out["fence_imp"] = run("fence_imp", lambda: barrier_lines(fence & ~fence_pass))
    wall = barrier.eq("wall")
    wall_pass = wall & (low | (height.isna() & t("wall").isin(LOW_WALL_TYPES)))
    out["wall_pass"] = run("wall_pass", lambda: barrier_lines(wall_pass))
    out["wall_imp"] = run("wall_imp", lambda: barrier_lines((wall & ~wall_pass) |
                                                             barrier.isin(IMPASSABLE_WALLS)))
    out["hedge"] = run("hedge", lambda: barrier_lines(barrier.eq("hedge")))
    out["hedge_area"] = run("hedge_area", lambda: _gdf(list(geoms[
        is_poly & barrier.eq("hedge") & t("area").eq("yes")]), crs))
    out["kerb"] = run("kerb", lambda: barrier_lines(barrier.eq("kerb") & ~t("kerb").isin(NON_KERB),
                                                    cut_gaps=False))
    out["crossing"] = run("crossing", lambda: _gdf(list(geoms[is_pt & barrier.isin(CROSSING_BARRIERS)]), crs))

    # ---------------- vegetace a povrchy ----------------
    private_garden = leisure.eq("garden") & (t("garden:type").isin({"residential", "private"}) |
                                             access.isin(PRIVATE_ACCESS))
    open_m = is_poly & building.eq("") & (
        landuse.isin(OPEN_LANDUSE) | (leisure.isin(OPEN_LEISURE) & ~private_garden) |
        natural.isin(OPEN_NATURAL)) | pitch_open | unpaved_area
    out["open"] = run("open", lambda: _gdf(list(geoms[open_m]), crs))
    out["rough_open"] = run("rough_open", lambda: _gdf(list(geoms[
        is_poly & (natural.eq("heath") | landuse.eq("brownfield"))]), crs))
    out["forest"] = run("forest", lambda: _gdf(list(geoms[
        is_poly & (natural.eq("wood") | landuse.eq("forest"))]), crs))
    out["veg_walk"] = run("veg_walk", lambda: _gdf(list(geoms[is_poly & natural.eq("scrub")]), crs))
    out["sand"] = run("sand", lambda: _gdf(list(geoms[
        pitch_sand | (is_poly & leisure.eq("playground") & surface.eq("sand"))]), crs))
    out["water"] = run("water", lambda: _gdf(list(geoms[is_poly & amenity.eq("fountain")]), crs))
    out["tram"] = run("tram", lambda: _gdf(list(geoms[
        is_line & railway.eq("tram") & ~tunnel.isin(TUNNEL_EXCL)]), crs))

    def tree_points():
        rows = [p for g in geoms[is_line & natural.eq("tree_row")] for p in _line_parts(g)]
        if not rows:
            return None
        trees = _union(list(geoms[is_pt & natural.eq("tree")]))
        pts = []
        for line in rows:
            n = max(1, int(line.length // TREE_ROW_SPACING))
            step = line.length / n
            for k in range(n + 1):
                p = line.interpolate(k * step)
                if trees is not None and p.distance(trees) < TREE_ROW_MIN_DIST:
                    continue
                pts.append(p)
        return _gdf(pts, crs)

    out["tree_pts"] = run("tree_pts", tree_points)

    # ---------------- 520 kam se nesmí ----------------
    def forbidden():
        explicit = is_poly & building.eq("") & hw.eq("") & (
            (access.isin(PRIVATE_ACCESS) & ~landuse.eq("residential")) |
            landuse.isin(FORBIDDEN_LANDUSE) | amenity.isin(FORBIDDEN_AMENITY) |
            man_made.isin(FORBIDDEN_MAN_MADE) | t("power").isin(FORBIDDEN_POWER) |
            private_garden)
        parts = list(geoms[explicit])
        gardens = run("zahrady", lambda: _private_gardens())
        if gardens is not None:
            parts.append(gardens)
        u = _union(parts)
        if u is None:
            return None
        return _gdf([_polys_only(u)], crs, MIN_PIECE_M2)

    def _private_gardens():
        res = _union(list(geoms[is_poly & landuse.eq("residential")]))
        if res is None or buildings_u is None:
            return None
        bld = gdf[bld_mask]
        btype = building[bld_mask]
        area = bld.geometry.area
        houses = bld[btype.isin(HOUSE_TYPES) |
                     (btype.eq("yes") & area.between(*HOUSE_YES_AREA))]
        if houses.empty:
            return None
        covered = [buildings_u, water_u]
        for k in ("paved", "paved_bridge", "open", "forest", "rough_open", "veg_walk"):
            g = out.get(k)
            if g is not None:
                covered.append(_union(list(g.geometry)))
        other = is_poly & building.eq("") & ~landuse.eq("residential") & (
            landuse.ne("") | leisure.ne("") | amenity.ne("") | natural.ne(""))
        covered += list(geoms[other])
        lines = unpaved_line | hw_line
        covered += [g.buffer(1.0) for g in geoms[lines]]
        cov = _union(covered)
        left = res.difference(cov) if cov is not None else res
        pieces = _gdf([_polys_only(left)], crs, GARDEN_MIN_AREA)
        if pieces is None:
            return None
        near = _union([g.buffer(HOUSE_TOUCH_M) for g in houses.geometry])
        keep = pieces[pieces.geometry.intersects(near)]
        return _union(list(keep.geometry)) if not keep.empty else None

    out["forbidden"] = run("forbidden", forbidden)

    # ---------------- obrys zpevněných ploch (501.1) ----------------
    def paved_edge():
        p = out.get("paved")
        if p is None:
            return None
        edges = _lines_only(_union(list(p.geometry.boundary)))
        if edges is None:
            return None
        if extent is not None:
            minx, maxx, miny, maxy = extent
            frame = shapely.box(minx, miny, maxx, maxy)
            # mimo výřez nic, a podél hrany mapy taky ne (tam plocha jen končí)
            edges = edges.intersection(frame).difference(frame.exterior.buffer(0.2))
        # u nájezdu na most (most má vlastní hrany 512) a pod 520 (to má obrys samo)
        for key, buf in (("paved_bridge", 0.3), ("forbidden", 0.0)):
            g = out.get(key)
            if g is not None and edges is not None and not edges.is_empty:
                cut = _union(list(g.geometry))
                edges = edges.difference(cut.buffer(buf) if buf else cut)
        return _gdf([_lines_only(edges)], crs)

    out["paved_edge"] = run("paved_edge", paved_edge)

    n = {k: (len(v) if v is not None else 0) for k, v in out.items()}
    print(f"[sprint_osm] {n}")
    return out


def sprint_building_mask(gdf_polys):
    """Budovy pro 521 ve sprintu: bez building=roof/carport (→ 522) a bez
    podzemních (location=underground)."""
    t = _Tags(gdf_polys)
    b = t("building")
    return b.ne("") & ~b.isin({"roof", "carport", "no"}) & \
        ~t("location").isin({"underground", "underwater"})


def sprint_canopy_mask(gdf_polys):
    """522 ve sprintu: building=roof/carport a amenity=shelter (plochy)."""
    t = _Tags(gdf_polys)
    return t("building").isin({"roof", "carport"}) | \
        (t("amenity").eq("shelter") & t("building").eq(""))

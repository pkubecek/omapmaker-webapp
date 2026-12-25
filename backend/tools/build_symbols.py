"""
build_symbols.py — vygeneruje symbols15.xml, symbols10.xml a symbols4.xml.

Jediné místo, kde se zadávají rozměry mapových znaků. Všechno je v MILIMETRECH
NA MAPĚ, přesně jak to udává norma; do XML se přepočítá samo.

  python tools/build_symbols.py           přepíše XML soubory v backend/
  python tools/build_symbols.py --check   jen ověří, že XML odpovídají tabulce

Zdroje:
  ISOM 2017-2 (vč. oprav do 23. 1. 2022)   1:15 000; 1:10 000 = zvětšeno na 150 %
  ISSprOM 2019-2, revize 6 (leden 2024)    1:4 000

Zkratky z norem: OM = vnější rozměr, IM = vnitřní rozměr, CC = osa–osa.
Barvy jsou přibližné odstíny pro obrazovku, normy je tu neřeší.
"""
import math
import os
import random
import sys
from xml.sax.saxutils import quoteattr

BACKEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PT_MM = 25.4 / 72        # 1 bod v mm

BROWN, BLACK, WHITE = "#d15c00", "#000000", "#ffffff"
BLUE, BLUE_LIGHT = "#21d1ff", "#90e8ff"
YELLOW, SAND, PAVED, OLIVE = "#ffba35", "#f7f2c2", "#e8ae80", "#9eba1d"
GREEN, GREEN_MID, GREEN_LIGHT, GREEN_DARK = "#3dff17", "#8aff73", "#c2ffba", "#0e990e"


def num(v):
    text = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


# ---------------------------------------------------------------------------
# Tvary bodových znaků (mm, osa y dolů, počátek = těžiště znaku podle normy)
# Každý tvar je seznam podcest: ("M"/"L"/"A"/"Z", souřadnice…)
# ---------------------------------------------------------------------------

def poly(*pts, close=True):
    path = [("M" if i == 0 else "L", *p) for i, p in enumerate(pts)]
    return path + ([("Z",)] if close else [])


def segs(*lines):
    return [c for x1, y1, x2, y2 in lines for c in (("M", x1, y1), ("L", x2, y2))]


def circle(diameter):
    r = diameter / 2
    return [("M", r, 0), ("A", r, 0, 1, -r, 0), ("A", r, 0, 1, r, 0), ("Z",)]


def ellipse(w, h):
    """Bézierova elipsa (w × h)."""
    a, b, k = w / 2, h / 2, 0.5523
    return [("M", 0, -b), ("C", a * k, -b, a, -b * k, a, 0), ("C", a, b * k, a * k, b, 0, b),
            ("C", -a * k, b, -a, b * k, -a, 0), ("C", -a, -b * k, -a * k, -b, 0, -b), ("Z",)]


def square(outer, line):
    h = (outer - line) / 2
    return poly((-h, -h), (h, -h), (h, h), (-h, h))


def triangle(side, line=0.0):
    """Rovnostranný trojúhelník s vnější stranou `side`; line = tloušťka obrysu."""
    s = side - line * math.sqrt(3)
    h = s * math.sqrt(3) / 2
    return poly((0, -h * 2 / 3), (s / 2, h / 3), (-s / 2, h / 3))


def u_shape(outer, line):
    """Půlkruh otevřený nahoru (111, 312)."""
    big, small = outer / 2, outer / 2 - line
    c = 4 / (3 * math.pi) * (big ** 3 - small ** 3) / (big ** 2 - small ** 2)
    r = (outer - line) / 2
    return [("M", -r, -c), ("A", r, 0, 0, r, -c)]


def v_shape(w, h, line, gravity):
    """V s vodorovně seříznutými konci (112, 203, 303); gravity = těžiště nad hrotem."""
    top, tip = gravity - h, gravity
    slope = math.atan2(h, w / 2)
    cut = line / math.sin(slope)          # vodorovná šířka ramene tloušťky `line`
    x = w / 2 - cut
    inner = tip - cut * math.tan(slope)
    return poly((-w / 2, top), (-x, top), (0, inner), (x, top), (w / 2, top), (0, tip))


def cross_x(outer, line, extra=0.0):
    """× s vnějším rozměrem `outer`; extra = prodloužení ramen (maska)."""
    h = outer / 2 - line / 2 * math.sqrt(0.5) + extra * math.sqrt(0.5)
    return segs((-h, -h, h, h), (-h, h, h, -h))


def star5(diameter):
    r = diameter / 2
    return segs(*[(0, 0, r * math.sin(math.radians(a)), -r * math.cos(math.radians(a)))
                  for a in range(0, 360, 72)])


def t_shape(size, line, gravity):
    return segs((-size / 2, line / 2 - gravity, size / 2, line / 2 - gravity),
                (0, -gravity, 0, size - gravity))


def arrow_t(size, line, gravity):
    """Krmelec 527: svislá čára a dvě ramena 60° od ní."""
    s60, c60 = math.sin(math.radians(60)), 0.5
    apex = line / 2 / s60 - gravity
    x = size / 2 - line / 2 * c60
    y = apex + x * c60 / s60
    return poly((-x, y), (0, apex), (x, y), close=False) + segs((0, apex, 0, size - gravity))


def dashed_square(outer, line, gap):
    """Čtverec 523 s mezerou uprostřed každé strany (nejmenší velikost zříceniny)."""
    h, g = (outer - line) / 2, gap / 2
    out = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        out += poly((sx * h, sy * g), (sx * h, sy * h), (sx * g, sy * h), close=False)
    return out


def crossing(length, gap, line, spread):
    """Dva oblouky „)(“ 710; gap = vnitřní mezera (IM), spread = rozevření konců."""
    y0 = gap / 2 + line / 2
    ctrl = (y0 - spread / 4) / 0.75
    x = length / 2
    return [c for s in (1, -1) for c in
            (("M", -x, s * spread), ("C", -x / 3, s * ctrl, x / 3, s * ctrl, x, s * spread))]


# Trojúhelník balvanového pole: strany 0,8 / 0,6 / 0,5 mm, počátek v těžišti
BOULDER = ((0.125, 0.377), (0.125, -0.423), (-0.249, 0.046))


def scatter_tile(density, min_cc, n=30, seed=1):
    """Opakovatelná dlaždice s nepravidelně rozmístěnými body: `density` bodů
    na mm² a nejmenší vzdálenost os `min_cc` (i přes hranu dlaždice)."""
    rng = random.Random(seed)
    size = math.sqrt(n / density)
    pts = [[rng.random() * size, rng.random() * size] for _ in range(n)]
    wrap = lambda d: d - size * round(d / size)
    # Odpuzuje se skoro do rozestupu nejhustší sítě, aby nevznikaly shluky a díry
    reach = max(min_cc * 1.02, 0.95 * math.sqrt(2 / (math.sqrt(3) * density)))
    for step in range(20_000):
        worst, move = min_cc, [[0.0, 0.0] for _ in pts]
        for i in range(n):
            for j in range(i):
                dx, dy = wrap(pts[i][0] - pts[j][0]), wrap(pts[i][1] - pts[j][1])
                d = math.hypot(dx, dy) or 1e-9
                worst = min(worst, d)
                if d < reach:
                    push = (reach - d) / d * 0.25
                    for k, s in ((i, 1), (j, -1)):
                        move[k][0] += s * dx * push
                        move[k][1] += s * dy * push
        if worst >= min_cc and step >= 40:
            break
        pts = [[(x + mx) % size, (y + my) % size] for (x, y), (mx, my) in zip(pts, move)]
    else:
        raise ValueError(f"Rozestup {min_cc} mm při hustotě {density}/mm² nejde splnit")
    return size, [(x, y, rng.random() * 360) for x, y in pts]


# ---------------------------------------------------------------------------
# Zápis XML
# ---------------------------------------------------------------------------

class SymbolSet:
    """Sbírá znaky zadané v mm normy a převádí je na jednotky XML."""

    def __init__(self, base_scale, enlarge=1.0):
        self.pt_per_mm = enlarge / PT_MM        # body: zvětšují se s měřítkem
        self.m_per_mm = base_scale / 1000       # metry v terénu: nemění se
        self.items = {}

    def pt(self, mm):
        return num(mm * self.pt_per_mm)

    def m(self, mm):
        return num(mm * self.m_per_mm)

    def dash(self, dash):
        return "solid" if not dash else f"(0, ({', '.join(self.pt(d) for d in dash)}))"

    def add(self, key, kind, name, elems):
        if key in self.items:
            raise ValueError(f"{key} je v tabulce dvakrát")
        self.items[key] = (kind, name, elems)

    def line(self, key, name, color, width, dash=None, ticks=None, dots=None, taper=None):
        """ticks: dict(w, every, segs, start?, at?) · dots: dict(d, every, start?, offsets?, half?)"""
        style = {"color": color, "linewidth": self.pt(width), "linestyle": self.dash(dash),
                 "capstyle": "butt"}
        if taper:
            style["taper"] = self.m(taper)
        elems = [("style", style)]
        if ticks:
            t = {"linewidth": self.pt(ticks["w"]), "color": color,
                 "segments": "(" + ", ".join(
                     "(" + ", ".join(self.m(v) for v in s) + ")" for s in ticks["segs"]) + ",)"}
            if "at" in ticks:
                t["at"] = ticks["at"]
            else:
                t["spacing"] = self.m(ticks["every"])
                t["start"] = self.m(ticks.get("start", ticks["every"] / 2))
            elems.append(("style_ticks", t))
        if dots:
            d = {"diameter": self.pt(dots["d"]), "color": color, "spacing": self.m(dots["every"]),
                 "start": self.m(dots.get("start", dots["every"] / 2))}
            if "offsets" in dots:
                d["offsets"] = "(" + ", ".join(self.m(o) for o in dots["offsets"]) + ")"
            if dots.get("half"):
                d["half"] = "1"
            elems.append(("style_dots", d))
        self.add(key, "line", name, elems)

    def dotted(self, key, name, color, diameter, cc):
        """Tečkovaná čára: nulové čárky s kulatými konci."""
        self.add(key, "line", name, [("style", {
            "color": color, "linewidth": self.pt(diameter),
            "linestyle": f"(0, (0.001, {self.pt(cc)}))", "capstyle": "round"})])

    def area(self, key, name, fill="none", edge="none", width=0, dash=None, extra=None):
        style = {"facecolor": fill, "edgecolor": edge, "linewidth": self.pt(width)}
        if dash:
            style["linestyle"] = self.dash(dash)
        style.update(extra or {})
        self.add(key, "area", name, [("style", style)])

    def hatch(self, key, name, color, stroke, cc, angle=0, dash=None, cross=False, **area):
        extra = {"hatchcolor": color, "hatchwidth": self.pt(stroke), "hatchdistance": self.pt(cc),
                 "hatchstyle": self.dash(dash), "hatchangle": num(angle)}
        if dash:
            extra["hatchstagger"] = "1"      # sousední řady posunuté o půl periody
        if cross:
            extra["hatchcross"] = "1"
        edge_dash = area.pop("edge_dash", None)
        self.area(key, name, dash=edge_dash, extra=extra, **area)

    def grid(self, key, name, color, diameter, cc, angle=45, **area):
        self.area(key, name, extra={"dotcolor": color, "dotsize": self.pt(diameter),
                                    "dotdistance": self.pt(cc), "dotangle": num(angle)}, **area)

    def scatter(self, key, name, color, density, min_cc, diameter=None, boulder=None, **area):
        size, pts = scatter_tile(density, min_cc, n=24 if boulder else 30, seed=int(key[3:6]))
        extra = {"dotcolor": color, "dottile": f"({self.pt(size)}, {self.pt(size)})",
                 "dotpattern": "(" + ", ".join(
                     f"({self.pt(x)}, {self.pt(y)}, {round(a) if boulder else 0})"
                     for x, y, a in pts) + ")"}
        if boulder:
            extra["dotpolygon"] = "(" + ", ".join(
                f"({self.pt(x * boulder)}, {self.pt(y * boulder)})" for x, y in BOULDER) + ")"
        else:
            extra["dotsize"] = self.pt(diameter)
        self.area(key, name, extra=extra, **area)

    def point(self, key, name, shape, color, line=0, fill=False, area=None):
        """line = tloušťka čáry (mm); fill=True = plný tvar bez obrysu."""
        parts = []
        for cmd, *v in shape:
            if cmd == "A":
                r, large, sweep, x, y = v
                parts.append(f"A {self.m(r)} {self.m(r)} 0 {large} {sweep} {self.m(x)} {self.m(y)}")
            else:
                parts.append(" ".join([cmd] + [self.m(c) for c in v]))
        style = {"facecolor": color if fill else "none", "edgecolor": "none" if fill else color,
                 "linewidth": self.pt(line)}
        elems = [("path", {"d": " ".join(parts)}), ("style", style)]
        if area:
            elems.append(("style_area", area))
        self.add(key, "point", name, elems)

    def xml(self, title):
        out = ["<?xml version='1.0' encoding='utf-8'?>",
               "<!--", f"  {title}", "",
               "  VYGENEROVÁNO z tools/build_symbols.py — needitovat ručně, rozměry v mm",
               "  se mění tam. Tloušťky, čárkování a rastry jsou v bodech, tvary bodových",
               "  znaků a vzory podél čar v metrech v terénu.", "-->", "<root>"]
        for key, (kind, name, elems) in self.items.items():
            out.append(f"    <!-- {name} -->")
            out.append(f'    <symbol id="{key}" type="{kind}">')
            for tag, attrs in elems:
                out.append(f"        <{tag} " + " ".join(
                    f"{k}={quoteattr(str(v))}" for k, v in attrs.items()) + " />")
            out.append("    </symbol>")
        return "\n".join(out + ["</root>", ""])


# ---------------------------------------------------------------------------
# Znaky společné oběma normám
# ---------------------------------------------------------------------------

def side_ticks(width, length, every):
    """Kolmé příčky srázů; délka od osy čáry."""
    return dict(w=width, every=every, segs=[(0, 0, 0, length)])


def fence_ticks(length, every, pair=0.0, width=0.14):
    """Šikmé příčky plotu (60°); pair = rozteč dvojice."""
    dx, dy = length * 0.5, length * math.sin(math.radians(60))
    offs = (-pair / 2, pair / 2) if pair else (0,)
    return dict(w=width, every=every, segs=[(o, 0, o + dx, dy) for o in offs])


def chevrons(arm, every, pair=0.0, width=0.14):
    """Šipky 528/529: dvě ramena délky `arm` pod 45°."""
    a = arm * math.sqrt(0.5)
    offs = (-pair / 2, pair / 2) if pair else (0,)
    return dict(w=width, every=every,
                segs=[(o, 0, o - a, s * a) for o in offs for s in (1, -1)])


def road(s, base, name, fill, casing, center=0.0, gap=0.18, line=0.18):
    """Silnice s černými okraji + varianta na mostě (bílá mezera a černé hrany 512)."""
    total = fill + 2 * casing
    s.line(base + "a", f"{name}: černé okraje", BLACK, total)
    s.line(base + "b", f"{name}: výplň", PAVED, fill)
    if center:
        s.line(base + "c", f"{name}: středová čára", BLACK, center)
    bridge(s, base, name, total, gap, line)


def bridge(s, base, name, total, gap=0.18, line=0.18, color=BLACK):
    s.line(base + "Ba", f"{name}, most: hrany", color, total + 2 * gap + 2 * line)
    s.line(base + "Bb", f"{name}, most: bílá mezera", WHITE, total + 2 * gap)


def railway(s):
    # 0,35 mm osa–osa bočních linek + linky 0,1 mm; bílá 1,0 mm, černá 1,5 mm
    s.line("sym509a", "509 Železnice: černý podklad", BLACK, 0.45)
    s.line("sym509b", "509 Železnice: bílé čárky", WHITE, 0.25, dash=(1.0, 1.5))
    bridge(s, "sym509", "509 Železnice", 0.45)


def stairs(s):
    s.line("sym532a", "532 Schody: okraje 0,1 mm", BLACK, 0.6)
    s.line("sym532b", "532 Schody: vnitřek 0,4 mm", PAVED, 0.4)
    s.line("sym532c", "532 Schody: stupně 0,1 mm po 0,5 mm", BLACK, 0.44, dash=(0.1, 0.4))


def ruin(s, k=1.0):
    dash = (0.5 * k, 0.25 * k)
    s.point("sym523", "523 Zřícenina (bod = nejmenší velikost, plocha = půdorys)",
            dashed_square(0.8 * k, 0.16 * k, dash[1]), BLACK, line=0.16 * k,
            area={"facecolor": "none", "edgecolor": BLACK, "linewidth": s.pt(0.16 * k),
                  "linestyle": s.dash(dash)})


# ---------------------------------------------------------------------------
# ISOM 2017-2 (rozměry v mm při 1:15 000)
# ---------------------------------------------------------------------------

def isom(enlarge):
    s = SymbolSet(15_000, enlarge)
    P = "#7d00be"

    # Terénní tvary
    s.line("sym101", "101 Vrstevnice", BROWN, 0.14)
    s.line("sym102", "102 Zesílená vrstevnice", BROWN, 0.25)
    s.line("sym103", "103 Doplňková vrstevnice", BROWN, 0.10, dash=(2.0, 0.2))
    s.line("sym104", "104 Sráz", BROWN, 0.18, ticks=side_ticks(0.14, 0.40 + 0.09, 0.5))
    s.line("sym105-1a", "105 Zemní val: čára", BROWN, 0.18)
    s.line("sym105-1b", "105 Zemní val: tečky", BROWN, 0, dots=dict(d=0.45, every=2.0))
    s.line("sym106", "106 Zbořený zemní val", BROWN, 0.18, dash=(1.65, 0.35),
           dots=dict(d=0.45, every=2.0, start=1.65 / 2))
    s.line("sym107", "107 Erozní rýha", BROWN, 0.25, taper=0.75)
    s.dotted("sym108", "108 Malá erozní rýha", BROWN, 0.25, 0.45)
    s.point("sym109", "109 Kupka", circle(0.5), BROWN, fill=True)
    s.point("sym110", "110 Protáhlá kupka", ellipse(0.4, 0.8), BROWN, fill=True)
    s.point("sym111", "111 Prohlubeň", u_shape(0.8, 0.18), BROWN, line=0.18)
    s.point("sym112", "112 Jáma", v_shape(0.7, 0.8, 0.18, 0.498), BROWN, fill=True)
    s.scatter("sym113", "113 Rozbitý povrch", BROWN, density=3.5, min_cc=0.50, diameter=0.2)
    s.scatter("sym114", "114 Velmi rozbitý povrch", BROWN, density=8, min_cc=0.32, diameter=0.2)
    s.point("sym115", "115 Výrazný terénní tvar", triangle(0.9, 0.18), BROWN, line=0.18)

    # Skály a kameny
    s.line("sym201", "201 Nepřekonatelný sráz", BLACK, 0.35,
           ticks=side_ticks(0.12, 0.40 + 0.175, 0.5))
    s.line("sym202", "202 Překonatelný sráz", BLACK, 0.25,
           ticks=side_ticks(0.12, 0.40 + 0.125, 0.5))
    for key, name in (("sym203-1", "203 Skalní jáma nebo jeskyně"),
                      ("sym203-2", "203 Jeskyně se zřetelným vchodem")):
        s.point(key, name, v_shape(0.7, 0.8, 0.16, 0.489), BLACK, fill=True)
    s.point("sym204", "204 Balvan", circle(0.4), BLACK, fill=True)
    s.point("sym205", "205 Velký balvan", circle(0.6), BLACK, fill=True)
    s.area("sym206", "206 Obrovský balvan (půdorys)", fill=BLACK)
    s.point("sym207", "207 Skupina balvanů", triangle(0.8), BLACK, fill=True)
    s.scatter("sym208", "208 Balvanové pole", BLACK, density=0.9, min_cc=0.90, boulder=1.0)
    s.scatter("sym209", "209 Husté balvanové pole", BLACK, density=2.5, min_cc=0.55, boulder=1.0)
    s.scatter("sym210", "210 Kamenitý povrch, pomalý běh", BLACK, density=3.5, min_cc=0.50, diameter=0.2)
    s.scatter("sym211", "211 Kamenitý povrch, chůze", BLACK, density=7, min_cc=0.34, diameter=0.2)
    s.scatter("sym212", "212 Kamenitý povrch, prodírání", BLACK, density=11, min_cc=0.27, diameter=0.2)
    s.grid("sym213", "213 Otevřený písčitý povrch", BLACK, 0.16, 0.45, fill=SAND)
    s.area("sym214", "214 Holá skála", fill="#aba9a9")
    s.line("sym215a", "215 Příkop: dvě linky 0,1 mm", BLACK, 0.30)
    s.line("sym215b", "215 Příkop: mezera 0,1 mm", WHITE, 0.10)

    # Voda
    s.area("sym301", "301 Nepřekonatelná vodní plocha", fill=BLUE, edge=BLACK, width=0.18)
    s.area("sym302", "302 Mělká vodní plocha", fill=BLUE_LIGHT, edge=BLUE, width=0.10)
    s.point("sym303", "303 Jáma s vodou", v_shape(0.7, 0.8, 0.18, 0.498), BLUE, fill=True)
    s.line("sym304", "304 Překonatelný vodní tok", BLUE, 0.30)
    s.line("sym305", "305 Malý vodní tok", BLUE, 0.18)
    s.line("sym306", "306 Občasný vodní tok", BLUE, 0.18, dash=(1.25, 0.25))
    s.hatch("sym307", "307 Nepřekonatelná bažina", BLUE, 0.25, 0.5, edge=BLACK, width=0.18)
    s.hatch("sym308", "308 Bažina", BLUE, 0.10, 0.3)
    s.dotted("sym309", "309 Úzká bažina", BLUE, 0.25, 0.45)
    s.hatch("sym310", "310 Nezřetelná bažina", BLUE, 0.10, 0.3, dash=(0.9, 0.25))
    s.point("sym311", "311 Studna, fontána, nádrž", square(0.8, 0.18), BLUE, line=0.18)
    s.point("sym312", "312 Pramen", u_shape(0.9, 0.18), BLUE, line=0.18)
    s.point("sym313", "313 Výrazný vodní objekt", star5(0.9), BLUE, line=0.16)

    # Vegetace
    s.area("sym401", "401 Otevřený prostor", fill=YELLOW)
    s.grid("sym402", "402 Otevřený prostor s roztroušenými stromy", WHITE, 0.4, 0.7, fill=YELLOW)
    s.area("sym403", "403 Divoký otevřený prostor", fill=SAND)
    s.grid("sym404", "404 Divoký otevřený prostor se stromy", WHITE, 0.5, 0.8, fill=SAND)
    s.area("sym405", "405 Les", fill=WHITE)
    s.area("sym406", "406 Pomalý běh", fill=GREEN_LIGHT)
    s.hatch("sym407", "407 Pomalý běh, dobrá viditelnost", GREEN, 0.12, 0.84, angle=90)
    s.area("sym408", "408 Chůze", fill=GREEN_MID)
    s.line("sym408l", "408 Živý plot, alej (nejmenší šířka)", GREEN_DARK, 0.30)
    s.hatch("sym409", "409 Chůze, dobrá viditelnost", GREEN, 0.14, 0.42, angle=90)
    s.area("sym410", "410 Prodírání", fill=GREEN)
    # 411 má v klíči stejnou zeleň jako 410, odlišuje ho jen obrys
    s.area("sym411", "411 Neprůchodná vegetace", fill=GREEN, edge=BLACK, width=0.12)
    s.grid("sym412a", "412 Orná půda", BLACK, 0.2, 0.8, angle=0, fill=YELLOW)
    s.area("sym412b", "412 Orná půda: hranice (415)", edge=BLACK, width=0.10)
    s.grid("sym413", "413 Sad", GREEN_MID, 0.45, 0.8, angle=0, fill=YELLOW)
    s.hatch("sym414", "414 Vinice", GREEN_DARK, 0.20, 0.85, angle=90, dash=(1.3, 0.6), fill=YELLOW)
    s.line("sym415", "415 Zřetelná hranice kultivace", BLACK, 0.10)
    s.line("sym216l", "415 Zřetelná hranice kultivace (vlastní vrstva)", BLACK, 0.10)
    s.area("sym416p", "416 Zřetelná hranice vegetace (obvod plochy)", edge=GREEN_DARK,
           width=0.14, dash=(0.3, 0.2))
    s.line("sym416l", "416 Zřetelná hranice vegetace", GREEN_DARK, 0.14, dash=(0.3, 0.2))
    s.point("sym417a", "417 Výrazný strom: bílá maska", circle(1.1), WHITE, fill=True)
    s.point("sym417b", "417 Výrazný strom", circle(0.9 - 0.18), GREEN_DARK, line=0.18)
    s.point("sym418a", "418 Výrazný keř", circle(0.6), GREEN_DARK, fill=True)
    s.point("sym418b", "418 Výrazný keř: střed", circle(0.2), WHITE, fill=True)
    s.point("sym419mask", "419 Výrazný vegetační objekt: bílá maska",
            cross_x(0.9, 0.18, extra=0.18), WHITE, line=0.36)
    s.point("sym419", "419 Výrazný vegetační objekt", cross_x(0.9, 0.18), GREEN_DARK, line=0.18)

    # Umělé objekty
    s.area("sym501", "501 Zpevněná plocha", fill=PAVED, edge=BLACK, width=0.10)
    s.line("sym501l", "501 Chodník z OSM jako čára (mimo normu)", PAVED, 1 / 3)
    road(s, "sym502D", "502 Dálnice", fill=0.78, casing=0.14, center=0.14)
    road(s, "sym502", "502 Široká silnice", fill=0.30, casing=0.14)
    s.line("sym503", "503 Silnice", BLACK, 0.35)
    bridge(s, "sym503", "503 Silnice", 0.35)
    s.line("sym504", "504 Vozová cesta", BLACK, 0.35, dash=(3.0, 0.25))
    s.line("sym505", "505 Pěší cesta", BLACK, 0.25, dash=(2.0, 0.25))
    s.line("sym506", "506 Pěšina", BLACK, 0.18, dash=(1.0, 0.25))
    s.line("sym507", "507 Nezřetelná pěšina", BLACK, 0.18, dash=(1.0, 0.25, 1.0, 0.8))
    s.line("sym508", "508 Průsek", BLACK, 0.14, dash=(2.0, 0.25))
    railway(s)
    s.line("sym510", "510 Vedení, lanovka", BLACK, 0.14,
           ticks=dict(w=0.14, at="vertices", segs=[(0, -0.37, 0, 0.37)]))
    s.point("sym511P", "511 Stožár vysokého napětí", square(0.8, 0.2), BLACK, line=0.2)
    s.line("sym512", "512 Most, tunel", BLACK, 0.18)
    s.line("sym513-1a", "513 Zeď: čára", BLACK, 0.14)
    s.line("sym513-1b", "513 Zeď: tečky", BLACK, 0, dots=dict(d=0.4, every=2.0))
    s.line("sym514", "514 Zbořená zeď", BLACK, 0.14, dash=(1.65, 0.35),
           dots=dict(d=0.4, every=2.0, start=1.65 / 2))
    s.line("sym515a", "515 Nepřekonatelná zeď: čára", BLACK, 0.25)
    s.line("sym515b", "515 Nepřekonatelná zeď: dvojice teček", BLACK, 0,
           dots=dict(d=0.6, every=3.0, offsets=(-0.4, 0.4)))
    s60 = math.sin(math.radians(60))
    s.line("sym516", "516 Plot", BLACK, 0.14, ticks=fence_ticks(0.40 + 0.07 / s60, 2.0))
    s.line("sym517", "517 Zbořený plot", BLACK, 0.14, dash=(1.65, 0.35),
           ticks=dict(fence_ticks(0.40 + 0.07 / s60, 2.0), start=1.65 / 2))
    s.line("sym518", "518 Nepřekonatelný plot", BLACK, 0.25,
           ticks=fence_ticks(0.40 + 0.125 / s60, 2.5, pair=0.6))
    s.point("sym519", "519 Průchod", segs((-0.3, -0.5, -0.3, 0.5), (0.3, -0.5, 0.3, 0.5)),
            BLACK, line=0.18)
    s.area("sym520", "520 Zákaz vstupu", fill=OLIVE, edge=BLACK, width=0.18)
    s.area("sym521", "521 Budova", fill=BLACK)
    s.area("sym522", "522 Přístřešek", fill="#cccccc", edge=BLACK, width=0.10)
    ruin(s)
    s.point("sym524a", "524 Vysoká věž: kříž", segs((0, -0.7, 0, 0.7), (-0.7, 0, 0.7, 0)),
            BLACK, line=0.16)
    s.point("sym524b", "524 Vysoká věž: kruh", circle(0.8), BLACK, fill=True)
    s.point("sym525", "525 Malá věž, posed", t_shape(1.0, 0.16, 0.308), BLACK, line=0.16)
    s.point("sym526a", "526 Mohyla, pomník: kruh", circle(0.8 - 0.16), BLACK, line=0.16)
    s.point("sym526b", "526 Mohyla, pomník: tečka", circle(0.14), BLACK, fill=True)
    s.point("sym527", "527 Krmelec", arrow_t(0.9, 0.16, 0.354), BLACK, line=0.16)
    s.line("sym528", "528 Výrazný liniový objekt", BLACK, 0.14, ticks=chevrons(0.5, 2.0))
    s.line("sym529", "529 Výrazný nepřekonatelný liniový objekt", BLACK, 0.25,
           ticks=chevrons(0.577, 2.0, pair=0.6))
    s.point("sym530", "530 Výrazný umělý objekt – kroužek", circle(0.8 - 0.16), BLACK, line=0.16)
    s.point("sym531", "531 Výrazný umělý objekt – křížek", cross_x(0.8, 0.16), BLACK, line=0.16)
    stairs(s)

    # Technické znaky
    s.line("sym601", "601 Magnetický poledník (modrý)", BLUE, 0.12)
    s.point("sym602", "602 Registrační křížek", segs((0, -2, 0, 2), (-2, 0, 2, 0)), BLACK, line=0.10)
    s.point("sym603", "603 Výšková kóta", circle(0.3), BLACK, fill=True)

    # Tratě
    s.point("sym701", "701 Start", triangle(6.0), P, line=0.35)
    s.point("sym702", "702 Výdej map", poly((-0.3, -1.25), (0.3, -1.25), (0.3, 1.25), (-0.3, 1.25)),
            P, fill=True)
    s.point("sym703", "703 Kontrola", circle(5.0), P, line=0.35)
    s.line("sym705", "705 Spojnice", P, 0.35)
    s.point("sym706a", "706 Cíl: vnější kruh", circle(6.0), P, line=0.35)
    s.point("sym706b", "706 Cíl: vnitřní kruh", circle(4.0), P, line=0.35)
    s.line("sym707", "707 Značený úsek", P, 0.35, dash=(2.0, 0.5))
    s.line("sym708", "708 Nepřekročitelná hranice", P, 0.7)
    s.hatch("sym709", "709 Zakázaná oblast", P, 0.2, 1.2, angle=45, cross=True,
            edge=P, width=0.25, edge_dash=(3.0, 0.5))
    s.point("sym710", "710 Přechod", crossing(3.0, 0.6, 0.35, 0.9), P, line=0.35)
    x = 1.5 - 0.35 / 2 * math.sqrt(0.5)
    s.line("sym711", "711 Zakázaná cesta: křížky", P, 0,
           ticks=dict(w=0.35, every=5.0, segs=[(-x, -x, x, x), (-x, x, x, -x)]))
    a, b = 2.0, 4 / 6
    s.point("sym712", "712 První pomoc", poly(
        (-b, -a), (b, -a), (b, -b), (a, -b), (a, b), (b, b), (b, a), (-b, a), (-b, b),
        (-a, b), (-a, -b), (-b, -b)), P, fill=True)
    h = (3.5 - 0.4) / 2
    s.point("sym713", "713 Občerstvení", poly((-h, -h), (h, -h), (h * 0.6, h), (-h * 0.6, h)),
            P, line=0.4)
    return s


# ---------------------------------------------------------------------------
# ISSprOM 2019-2, revize 6 (rozměry v mm při 1:4 000)
# ---------------------------------------------------------------------------

def issprom():
    s = SymbolSet(4_000)
    P, PU = "#c800c8", "#a000a0"      # spodní (přetisková) a horní (výpalová) fialová
    K = 1.5       # znaky, které ISSprOM nemá: rozměr z ISOM zvětšený na 150 %

    # Terénní tvary
    s.line("sym101", "101 Vrstevnice", BROWN, 0.21)
    s.line("sym102", "102 Zesílená vrstevnice", BROWN, 0.30)
    s.line("sym103", "103 Doplňková vrstevnice", BROWN, 0.15, dash=(3.0, 0.3))
    s.line("sym104", "104 Zemní sráz", BROWN, 0.27, ticks=side_ticks(0.21, 0.75, 0.75))
    s.line("sym105-1a", "105.1 Zemní val: čára", BROWN, 0.27)
    s.line("sym105-1b", "105.1 Zemní val: tečky", BROWN, 0, dots=dict(d=0.7, every=3.75))
    s.line("sym105-2", "105.2 Opěrný zemní val", BROWN, 0.27,
           dots=dict(d=0.7, every=1.9, half=True))
    s.line("sym107", "107 Erozní rýha", BROWN, 0.37, taper=0.75)
    s.dotted("sym108", "108 Malá erozní rýha", BROWN, 0.37, 0.6)
    s.point("sym109", "109 Malá kupka", circle(0.75), BROWN, fill=True)
    s.point("sym110", "110 Malá protáhlá kupka", ellipse(0.6, 1.2), BROWN, fill=True)
    s.point("sym111", "111 Malá prohlubeň", u_shape(1.2, 0.25), BROWN, line=0.25)
    s.point("sym112", "112 Jáma", v_shape(1.1, 1.25, 0.25, 0.778), BROWN, fill=True)
    s.scatter("sym113", "113 Rozbitý povrch", BROWN, density=2.2, min_cc=0.62, diameter=0.3)
    s.point("sym115", "115 Výrazný terénní objekt", triangle(1.35, 0.25), BROWN, line=0.25)

    # Skály a kameny
    s.line("sym201", "201 Nepřekonatelný sráz", BLACK, 0.50, ticks=side_ticks(0.18, 0.75, 0.75))
    s.line("sym202", "202 Překonatelný sráz", BLACK, 0.30, ticks=side_ticks(0.18, 0.75, 0.75))
    for key, name in (("sym203-1", "203 Kamenná jáma nebo jeskyně"),
                      ("sym203-2", "203 Jeskyně se zřetelným vchodem")):
        s.point(key, name, v_shape(1.1, 1.25, 0.25, 0.778), BLACK, fill=True)
    s.point("sym204", "204 Balvan", circle(0.6), BLACK, fill=True)
    s.point("sym205", "205 Velký balvan", circle(0.9), BLACK, fill=True)
    s.area("sym206", "206 Obrovský balvan (půdorys)", fill=BLACK)
    s.point("sym207", "207 Shluk balvanů", triangle(1.2), BLACK, fill=True)
    s.scatter("sym208", "208 Balvanové pole", BLACK, density=0.5, min_cc=1.25, boulder=1.2)
    s.scatter("sym209", "209 Husté balvanové pole (v ISSprOM není)", BLACK,
              density=1.7, min_cc=0.66, boulder=1.2)
    s.scatter("sym210", "210 Kamenitý povrch", BLACK, density=2.2, min_cc=0.62, diameter=0.25)
    s.grid("sym213", "213 Otevřený písčitý povrch", BLACK, 0.18, 0.5, fill=SAND)
    s.area("sym214", "214 Holá skála", fill="#b3b3b3")
    s.line("sym215a", "215 Příkop: dvě linky (v ISSprOM není)", BLACK, 0.30 * K)
    s.line("sym215b", "215 Příkop: mezera (v ISSprOM není)", WHITE, 0.10 * K)

    # Voda
    s.area("sym301", "301 Nepřekonatelné vodní těleso", fill=BLUE, edge=BLACK, width=0.18)
    s.area("sym302", "302 Mělké vodní těleso", fill=BLUE_LIGHT, edge=BLUE, width=0.18)
    s.point("sym303", "303 Jáma s vodou", v_shape(1.1, 1.25, 0.25, 0.778), BLUE, fill=True)
    s.line("sym304", "304 Překonatelný vodní tok (v ISSprOM není)", BLUE, 0.30 * K)
    s.line("sym305", "305 Malý překonatelný vodní tok", BLUE, 0.21)
    s.line("sym306", "306 Občasný vodní tok", BLUE, 0.21, dash=(1.87, 0.37))
    s.hatch("sym307", "307 Nepřekonatelná bažina", BLUE, 0.25, 0.5, edge=BLACK, width=0.18)
    s.hatch("sym308", "308 Bažina", BLUE, 0.12, 0.38)
    s.dotted("sym309", "309 Úzká bažina", BLUE, 0.37, 0.6)
    s.hatch("sym310", "310 Nezřetelná bažina", BLUE, 0.12, 0.38, dash=(1.0, 0.35))
    s.point("sym311", "311 Malá fontána nebo studna", square(0.9, 0.25), BLUE, line=0.25)
    s.point("sym312", "312 Pramen", u_shape(1.2, 0.25), BLUE, line=0.25)
    s.point("sym313", "313 Výrazný vodní objekt", star5(1.2), BLUE, line=0.25)

    # Vegetace
    rough = "#ffd685"
    s.area("sym401", "401 Otevřený prostor", fill=YELLOW)
    s.grid("sym402", "402 Otevřený prostor s rozptýlenými stromy", WHITE, 0.6, 0.75, fill=YELLOW)
    s.area("sym403", "403 Divoký otevřený prostor", fill=rough)
    s.grid("sym404", "404 Divoký otevřený prostor se stromy", WHITE, 0.7, 1.0, fill=rough)
    s.area("sym405", "405 Les", fill=WHITE)
    s.area("sym406", "406 Pomalý běh", fill="#a8f090")
    s.hatch("sym407", "407 Pomalý běh, dobrá viditelnost", GREEN_DARK, 0.12, 0.84, angle=90)
    s.area("sym408", "408 Chůze", fill=GREEN)
    s.line("sym408l", "408 Liniová vegetace (nejmenší šířka)", GREEN_DARK, 0.40)
    s.hatch("sym409", "409 Chůze, dobrá viditelnost", GREEN_DARK, 0.14, 0.42, angle=90)
    s.area("sym410", "410 Prodírání", fill=GREEN_DARK)
    s.line("sym410l", "411 Živý plot (nejmenší šířka)", GREEN_DARK, 0.40)
    s.area("sym411", "411 Nepřekonatelná vegetace", fill="#006600", edge=BLACK, width=0.14)
    s.grid("sym412a", "412 Obdělávaná půda", BLACK, 0.2, 0.8, angle=0, fill=YELLOW)
    s.area("sym412b", "412 Obdělávaná půda: bez obrysu (zůstává kvůli GPKG)")
    s.grid("sym413", "413 Sad", GREEN_DARK, 0.68, 1.2, angle=0, fill=YELLOW)
    s.hatch("sym414", "414 Vinice", GREEN_DARK, 0.30, 1.3, angle=90, dash=(2.0, 0.9), fill=YELLOW)
    s.line("sym415", "415 Zřetelná hranice obdělávané půdy", BLACK, 0.15)
    s.line("sym216l", "415 Zřetelná hranice obdělávané půdy (vlastní vrstva)", BLACK, 0.15)
    s.add("sym416p", "area", "416 Zřetelná hranice vegetace (obvod plochy)", [("style", {
        "facecolor": "none", "edgecolor": BLACK, "linewidth": s.pt(0.25),
        "linestyle": f"(0, (0.001, {s.pt(0.6)}))", "capstyle": "round"})])
    s.dotted("sym416l", "416 Zřetelná hranice vegetace", BLACK, 0.25, 0.6)
    s.point("sym417a", "417 Výrazný strom: bílá maska", circle(1.4), WHITE, fill=True)
    s.point("sym417b", "417 Výrazný strom", circle(1.2 - 0.25), GREEN_DARK, line=0.25)
    s.point("sym418a", "418 Výrazný keř", circle(0.8), GREEN_DARK, fill=True)
    s.point("sym418b", "418 Výrazný keř: střed", circle(0.2), WHITE, fill=True)
    s.point("sym419mask", "419 Výrazný vegetační objekt: bílá maska",
            cross_x(1.2, 0.25, extra=0.25), WHITE, line=0.5)
    s.point("sym419", "419 Výrazný vegetační objekt", cross_x(1.2, 0.25), GREEN_DARK, line=0.25)

    # Umělé objekty
    s.area("sym501", "501 Zpevněná plocha (obrys kreslí 501.1)", fill=PAVED)
    s.line("sym501-1", "501.1 Schod nebo okraj zpevněné plochy", BLACK, 0.10)
    s.line("sym501-2", "501.2 Okraj zpevněné plochy v nižší úrovni", BLACK, 0.10, dash=(0.7, 0.2))
    s.grid("sym501-3", "501.3 Zpevněná plocha se stromy", WHITE, 0.6, 0.75, fill=PAVED)
    s.line("sym501l", "501 Zpevněná cesta 2 m jako čára", PAVED, 0.50)
    # 502–504 v ISSprOM nejsou (silnice se kreslí v půdorysu jako 501). Použijí se
    # jen bez OSM půdorysu; záměrně o ~30 % širší než ISOM, protože data nemají
    # šířku vozovky.
    pt = PT_MM
    s.line("sym502Da", "502 Dálnice: černé okraje (v ISSprOM není)", BLACK, 5.64 * pt)
    s.line("sym502Db", "502 Dálnice: výplň", PAVED, 4.09 * pt)
    s.line("sym502Dc", "502 Dálnice: středová čára", BLACK, 0.77 * pt)
    s.line("sym502DBa", "502 Dálnice, most: hrany", BLACK, 8.24 * pt)
    s.line("sym502DBb", "502 Dálnice, most: bílá mezera", WHITE, 7.59 * pt)
    s.line("sym502a", "502 Silnice: černé okraje (v ISSprOM není)", BLACK, 2.76 * pt)
    s.line("sym502b", "502 Silnice: výplň", PAVED, 1.66 * pt)
    s.line("sym502Ba", "502 Silnice, most: hrany", BLACK, 7.11 * pt)
    s.line("sym502Bb", "502 Silnice, most: bílá mezera", WHITE, 5.16 * pt)
    s.line("sym503", "503 Silnice (v ISSprOM není)", PAVED, 1.93 * pt)
    s.line("sym503Ba", "503 Silnice, most: hrany", PAVED, 5.84 * pt)
    s.line("sym503Bb", "503 Silnice, most: bílá mezera", WHITE, 3.89 * pt)
    s.line("sym504", "504 Vozová cesta (v ISSprOM není)", BLACK, 1.93 * pt, dash=(3.0 * K, 0.25 * K))
    # 505: výplň (IM) + černě čárkované okraje, které posouvá vector_layers.py
    s.line("sym505", "505 Nezpevněná pěšina 1,4 m: výplň", PAVED, 0.35)
    s.line("sym505-2", "505 Nezpevněná cesta 2 m: výplň", PAVED, 0.50)
    s.line("sym505b", "505 Čárkovaný okraj", BLACK, 0.12, dash=(2.0, 0.25))
    s.line("sym506", "506 Malá nezpevněná pěšina", BLACK, 0.27, dash=(1.5, 0.37))
    s.line("sym507", "507 Nezřetelná pěšina", BLACK, 0.27, dash=(1.5, 0.37, 1.5, 1.5))
    s.line("sym508", "508 Úzký průsek", BLACK, 0.21, dash=(4.5, 0.75))
    railway(s)
    s.line("sym509-2", "509.2 Tramvaj: linky 0,08 mm, celkem 0,3 mm", "#808080", 0.30)
    s.line("sym509-2b", "509.2 Tramvaj: mezera mezi linkami", PAVED, 0.30 - 2 * 0.08)
    s.line("sym510", "510 Vedení, lanovka", BLACK, 0.14,
           ticks=dict(w=0.14, at="vertices", segs=[(0, -0.37, 0, 0.37)]))
    s.line("sym511a", "511 Hlavní elektrické vedení (jedna linka)", BLACK, 0.14)
    s.point("sym511P", "511 Stožár vysokého napětí", square(0.8, 0.2), BLACK, line=0.2)
    s.line("sym512-1", "512 Hrana mostu (šířka jako 515)", BLACK, 0.40)
    s.line("sym512-2", "512.2 Podchod nebo tunel", BLACK, 0.20, dash=(0.25, 0.2))
    s.hatch("sym512-3", "512.3 Oblast průběžná v nižší úrovni", WHITE, 0.3, 0.6, angle=45)
    s.line("sym513-1a", "513.1 Překonatelná zeď: čára", BLACK, 0.21)
    s.line("sym513-1b", "513.1 Překonatelná zeď: tečky", BLACK, 0, dots=dict(d=0.6, every=3.75))
    s.line("sym513-2a", "513.2 Překonatelná opěrná zeď: čára", BLACK, 0.21)
    s.line("sym513-2b", "513.2 Překonatelná opěrná zeď: půltečky", BLACK, 0,
           dots=dict(d=0.6, every=1.9, half=True))
    s.line("sym515a", "515 Nepřekonatelná zeď", BLACK, 0.40)
    s.line("sym515b", "515 Nepřekonatelná zeď (v ISSprOM bez teček)", BLACK, 0.40)
    s.line("sym516", "516 Překonatelný plot", BLACK, 0.21, ticks=fence_ticks(0.75, 3.75))
    s.line("sym518", "518 Nepřekonatelný plot", BLACK, 0.40, ticks=fence_ticks(0.75, 3.75, pair=0.9))
    s.point("sym519", "519 Průchod", segs((-0.625, -0.7, -0.625, 0.7), (0.625, -0.7, 0.625, 0.7)),
            BLACK, line=0.25)
    s.area("sym520", "520 Oblast se zákazem vstupu", fill=OLIVE, edge=BLACK, width=0.10)
    s.area("sym521", "521 Budova", fill="#808080", edge=BLACK, width=0.14)
    s.area("sym522", "522 Zastřešení", fill="#cccccc", edge=BLACK, width=0.10)
    s.point("sym522-1", "522.1 Pilíř", square(0.5, 0), BLACK, fill=True)
    ruin(s, K)
    s.point("sym524a", "524 Vysoká věž: kříž", segs((0, -1.05, 0, 1.05), (-1.05, 0, 1.05, 0)),
            BLACK, line=0.25)
    s.point("sym524b", "524 Vysoká věž: kruh", circle(1.2), BLACK, fill=True)
    s.point("sym525", "525 Malá věž", t_shape(1.5, 0.22, 0.46), BLACK, line=0.22)
    s.point("sym526a", "526 Mohyla, pomník: kruh", circle(1.0 - 0.22), BLACK, line=0.22)
    s.point("sym526b", "526 Mohyla, pomník: tečka", circle(0.2), BLACK, fill=True)
    s.point("sym527", "527 Krmelec", arrow_t(1.5, 0.22, 0.58), BLACK, line=0.22)
    s.line("sym528", "528 Výrazný liniový objekt", BLACK, 0.21, ticks=chevrons(0.75, 3.75))
    s.line("sym529", "529 Výrazný nepřekonatelný liniový objekt", BLACK, 0.40,
           ticks=chevrons(0.75, 3.75, pair=0.9))
    s.point("sym530", "530 Výrazný umělý objekt – kroužek", circle(1.0 - 0.22), BLACK, line=0.22)
    s.point("sym531", "531 Výrazný umělý objekt – křížek", cross_x(1.2, 0.22), BLACK, line=0.22)
    stairs(s)
    s.grid("sym533", "533 Oblast s překážkami", "#808080", 0.55, 0.75)

    # Technické znaky (poledník černý 0,14 mm; modrý by byl 0,18 mm)
    s.line("sym601", "601 Magnetický poledník", BLACK, 0.14)

    # Tratě
    s.point("sym701", "701 Start", triangle(7.0), P, line=0.35)
    s.point("sym702", "702 Výdej map", poly((-0.3, -1.25), (0.3, -1.25), (0.3, 1.25), (-0.3, 1.25)),
            PU, fill=True)
    s.point("sym703", "703 Kontrola", circle(6.0), P, line=0.35)
    s.line("sym705", "705 Spojnice", P, 0.35)
    s.point("sym706a", "706 Cíl: vnitřní kruh", circle(5.0), P, line=0.35)
    s.point("sym706b", "706 Cíl: vnější kruh", circle(7.0), P, line=0.35)
    s.line("sym707", "707 Značený úsek", PU, 0.35, dash=(2.0, 0.75))
    s.line("sym708", "708 Nepřekročitelná hranice", P, 1.0)
    s.hatch("sym709", "709 Zakázaná oblast", PU, 0.2, 1.2, angle=45, cross=True)
    s.point("sym710-1", "710.1 Bod přechodu", crossing(4.5, 1.0, 0.5, 1.5), P, line=0.5)
    s.line("sym710-2", "710.2 Úsek přechodu (jedna linka)", PU, 0.35)
    s.area("sym714", "714 Dočasná stavba", fill="#c869c8", edge=PU, width=0.10)
    s.point("sym715", "715 Pokračování po výměně mapy",
            circle(6.0) + triangle((3.0 + 0.35 / 2) * math.sqrt(3), 0.35), P, line=0.35)
    return s


def build_all():
    """{název souboru: obsah}"""
    return {
        "symbols15.xml": isom(1.0).xml("Mapový klíč 1:15 000 podle ISOM 2017-2"),
        "symbols10.xml": isom(1.5).xml("Mapový klíč 1:10 000 podle ISOM 2017-2 (zvětšeno na 150 %)"),
        "symbols4.xml": issprom().xml("Mapový klíč 1:4 000 podle ISSprOM 2019-2, revize 6"),
    }


def main():
    check, bad = "--check" in sys.argv[1:], []
    for name, text in build_all().items():
        path = os.path.join(BACKEND, name)
        if check:
            with open(path, encoding="utf-8") as f:
                if f.read() != text:
                    bad.append(name)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print(f"{name}: hotovo")
    if bad:
        sys.exit(f"Neodpovídá tabulce, spusť tools/build_symbols.py: {', '.join(bad)}")


if __name__ == "__main__":
    main()

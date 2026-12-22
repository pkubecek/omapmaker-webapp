"""
core/laz_thin.py — zmenšení mračna průměrováním po buňkách.

Dřív se z každého souboru náhodně vybralo nejvýš 2,5 M bodů BEZ OHLEDU na
plochu: u oblasti 7 × 7 km zbyl jeden bod na ~20 m² (rozestup ~4,5 m), takže
kupky, prohlubně ani okraje porostů neměly z čeho vyjít. Teď se body v každé
buňce zprůměrují — detail je všude stejný bez ohledu na velikost oblasti,
průměr navíc potlačí šum měření a objem dat je omezený plochou.
"""
import numpy as np

SMALL_AREA_KM2 = 10.0


def cell_size(kind: str, area_km2: float) -> float:
    """Buňka v metrech. Malé oblasti jemněji, velké tak, ať se vejdou do RAM/disku."""
    if area_km2 <= SMALL_AREA_KM2:
        return 1.0
    return 1.5 if kind == "dtm" else 2.0


def class_mask(kind: str, classification: np.ndarray) -> np.ndarray:
    """dtm → jen terén (2, 8); dsm → vše kromě šumu (7, 18)."""
    if kind == "dtm":
        return (classification == 2) | (classification == 8)
    return (classification != 7) & (classification != 18)


def cell_mean(x, y, z, cell: float):
    """Jeden průměrný bod (x, y, z) za každou neprázdnou buňku. Buňky jsou
    zarovnané na násobky `cell`, takže opakované použití na sebe navazuje."""
    n = len(x)
    if n == 0:
        return x, y, z
    ix = np.floor(x / cell).astype(np.int64)
    iy = np.floor(y / cell).astype(np.int64)
    ix -= ix.min()
    iy -= iy.min()
    ny = int(iy.max()) + 1
    key = ix * ny + iy
    size = (int(ix.max()) + 1) * ny
    if size > 20 * n + 1_000_000:      # řídká data přes velkou plochu
        _, key = np.unique(key, return_inverse=True)
        size = int(key.max()) + 1
    cnt = np.bincount(key, minlength=size)
    used = cnt > 0
    cnt = cnt[used]
    # posun k počátku kvůli přesnosti součtů
    out = []
    for v in (x, y, z):
        v0 = v[0]
        out.append(np.bincount(key, weights=v - v0, minlength=size)[used] / cnt + v0)
    return tuple(out)


class CellMeanLazWriter:
    """Zápis sloučeného LAZ zprůměrovaného po buňkách. Body se sbírají po
    zdrojových dlaždicích; end_source() je dopíše, takže v RAM je vždy nejvýš
    jedna už zmenšená dlaždice."""

    def __init__(self, path: str, header, kind: str, cell: float):
        import laspy
        self._header = header
        self._kind = kind
        self._cell = cell
        self._out = laspy.open(path, mode="w", header=header)
        self._parts: list = []
        self.total = 0       # použitelných bodů na vstupu
        self.written = 0

    def write(self, x, y, z, classification):
        m = class_mask(self._kind, np.asarray(classification))
        n = int(np.count_nonzero(m))
        if n == 0:
            return
        self.total += n
        self._parts.append(cell_mean(np.asarray(x)[m], np.asarray(y)[m], np.asarray(z)[m], self._cell))

    def end_source(self):
        if not self._parts:
            return
        import laspy
        x, y, z = cell_mean(*(np.concatenate(p) for p in zip(*self._parts)), self._cell)
        self._parts = []
        cls = 2 if self._kind == "dtm" else 1
        for i in range(0, len(x), 1_000_000):
            s = slice(i, i + 1_000_000)
            rec = laspy.ScaleAwarePointRecord.zeros(len(x[s]), header=self._header)
            rec.x, rec.y, rec.z = x[s], y[s], z[s]
            rec.classification = np.full(len(x[s]), cls, dtype=np.uint8)
            self._out.write_points(rec)
        self.written += len(x)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if exc[0] is None:
            self.end_source()
        self._parts = []
        self._out.close()
        return False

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

BUILDING = 6            # třída LAS
BUILDING_SHARE = 0.25   # podíl bodů budovy, od kterého je celá buňka budova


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


def surface_class(building_share: np.ndarray) -> np.ndarray:
    """Třída zprůměrovaných bodů povrchu: 6 = budova, 1 = ostatní."""
    return np.where(building_share >= BUILDING_SHARE, BUILDING, 1).astype(np.uint8)


def cell_mean(x, y, z, cell: float, *extra):
    """Jeden průměrný bod (x, y, z, další hodnoty) za každou neprázdnou buňku. Buňky
    jsou zarovnané na násobky `cell`, takže opakované použití na sebe navazuje."""
    n = len(x)
    if n == 0:
        return (x, y, z, *extra)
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
    for v in (x, y, z, *extra):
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
        classification = np.asarray(classification)
        m = class_mask(self._kind, classification)
        n = int(np.count_nonzero(m))
        if n == 0:
            return
        self.total += n
        self._parts.append(cell_mean(np.asarray(x)[m], np.asarray(y)[m], np.asarray(z)[m], self._cell,
                                     (classification[m] == BUILDING).astype(float)))

    def end_source(self):
        if not self._parts:
            return
        import laspy
        x, y, z, b = (np.concatenate(p) for p in zip(*self._parts))
        x, y, z, b = cell_mean(x, y, z, self._cell, b)
        self._parts = []
        cls = np.full(len(x), 2, dtype=np.uint8) if self._kind == "dtm" else surface_class(b)
        for i in range(0, len(x), 1_000_000):
            s = slice(i, i + 1_000_000)
            rec = laspy.ScaleAwarePointRecord.zeros(len(x[s]), header=self._header)
            rec.x, rec.y, rec.z = x[s], y[s], z[s]
            rec.classification = cls[s]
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


def thin_tile(paths: list, out_path: str, kind: str, cancel_check=None, cell: float = 1.0) -> int:
    """Zmenší dlaždici z ČÚZK na to, co aplikace opravdu používá, a vrátí počet bodů.

    dtm: body terénu beze změny (DMR 5G je řídký, ~0,2 bodu/m²).
    dsm: jeden průměrný bod na buňku 1 m (z 25 bodů/m² → 75× menší soubor),
         budovy zůstanou označené třídou 6.
    Součty se sčítají rovnou do mřížky, takže RAM nezávisí na počtu bodů."""
    import laspy
    header = laspy.LasHeader(point_format=0, version="1.2")
    header.scales = np.array([0.01, 0.01, 0.01])
    parts = []
    for path in paths:
        with laspy.open(path) as fh:
            h = fh.header
            x0, y0 = np.floor(h.x_min / cell) * cell, np.floor(h.y_min / cell) * cell
            nx = int((h.x_max - x0) / cell) + 1
            ny = int((h.y_max - y0) / cell) + 1
            sums = None if kind == "dtm" else np.zeros((5, nx * ny))
            for chunk in fh.chunk_iterator(1_000_000):
                if cancel_check and cancel_check():
                    from .cancellation import DownloadCancelled
                    raise DownloadCancelled()
                clas = np.asarray(chunk.classification)
                m = class_mask(kind, clas)
                x, y, z = (np.asarray(v)[m] for v in (chunk.x, chunk.y, chunk.z))
                if sums is None:
                    parts.append((x, y, z, np.zeros(len(x))))
                    continue
                dx, dy = x - x0, y - y0
                key = (dx / cell).astype(np.int64) * ny + (dy / cell).astype(np.int64)
                if not len(key):
                    continue
                # jen pás buněk, kterého se kus dat týká (body jdou po řadách)
                k0 = int(key.min())
                key -= k0
                for row, w in zip(sums, (None, dx, dy, z, clas[m] == BUILDING)):
                    b = np.bincount(key, weights=w)
                    row[k0:k0 + len(b)] += b
            if sums is not None:
                used = sums[0] > 0
                n = sums[0][used]
                parts.append((sums[1][used] / n + x0, sums[2][used] / n + y0, sums[3][used] / n,
                              sums[4][used] / n))
                del sums
    x, y, z, b = (np.concatenate(v) for v in zip(*parts)) if parts else (np.empty(0),) * 4
    cls = np.full(len(x), 2, dtype=np.uint8) if kind == "dtm" else surface_class(b)
    if len(x):
        header.offsets = np.array([np.floor(x.min()), np.floor(y.min()), 0.0])
    with laspy.open(out_path, mode="w", header=header) as out:
        for i in range(0, len(x), 1_000_000):
            s = slice(i, i + 1_000_000)
            rec = laspy.ScaleAwarePointRecord.zeros(len(x[s]), header=header)
            rec.x, rec.y, rec.z = x[s], y[s], z[s]
            rec.classification = cls[s]
            out.write_points(rec)
    return len(x)

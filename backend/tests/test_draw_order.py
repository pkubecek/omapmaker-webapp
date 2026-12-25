"""Co leží na mapě nad čím (draw_order v core/symbols.py).

Spuštění (z adresáře backend/):  python -m unittest tests.test_draw_order -v
"""
import re
import unittest
from pathlib import Path

from app.core.symbols import draw_order

SRC = Path(__file__).parents[1] / "app" / "core"


def z_of(sym, scale=10_000):
    """Pořadí, se kterým se znak opravdu kreslí (nejnižší místo mimo mosty)."""
    text = (SRC / "vector_layers.py").read_text(encoding="utf-8")
    found = re.findall(rf'"{sym}",\s*([\d.]+)', text)
    zs = [draw_order(sym, float(z), scale) for z in found if float(z) < 60]
    return min(zs), max(zs)


class DrawOrder(unittest.TestCase):
    contour = draw_order("sym102", 50)

    def test_above_contours(self):
        for scale in (4_000, 10_000):
            for sym in ("sym521", "sym301", "sym304", "sym305", "sym306", "sym506", "sym508", "sym509a",
                        "sym205", "sym417a", "sym522", "sym416p"):
                self.assertGreater(z_of(sym, scale)[0], self.contour, sym)
        self.assertGreater(z_of("sym503")[0], self.contour)
        for sym in ("sym201", "sym202", "sym206"):
            self.assertGreater(draw_order(sym, 51), self.contour)

    def test_below_contours(self):
        for sym in ("sym401", "sym412a", "sym412b", "sym501", "sym520", "sym308", "sym310", "sym213"):
            self.assertLess(z_of(sym)[1], self.contour, sym)
        for sym in ("sym503", "sym505"):                     # sprint: hnědá zpevněná plocha
            self.assertLess(z_of(sym, 4_000)[1], self.contour, sym)

    def test_buildings_roads_water(self):
        building = z_of("sym521")[0]
        for sym in ("sym301", "sym304", "sym501", "sym503", "sym505", "sym506", "sym502b", "sym109"):
            self.assertGreater(building, z_of(sym)[1], sym)
        self.assertGreater(z_of("sym503")[0], z_of("sym301")[1])
        self.assertGreater(z_of("sym502b")[0], z_of("sym503")[1])
        self.assertGreater(draw_order("sym503", 67), building)          # most


if __name__ == "__main__":
    unittest.main()

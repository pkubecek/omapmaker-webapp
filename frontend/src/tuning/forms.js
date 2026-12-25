/**
 * Kupky 109, prohlubně 111 a jámy 112: výběr z kandidátů, které našel server.
 * Stejná pravidla jako select_forms v backend/app/core/microrelief.py.
 */
const PIT_SIDE_DEG = 25;

const steepSides = (h, d) => Math.atan(0.607 * h / (d / 2.355)) * 180 / Math.PI >= PIT_SIDE_DEG;

/** cands: řádky x, y, výška, průměr, síla, znaménko. Vrací { kód: [x, y, …] }. */
export function selectForms(cands, p) {
  const out = { 109: [], 111: [], 112: [] };
  const eps = 1e-5;                                    // data jsou v menší přesnosti
  for (let k = 0; k < cands.length; k += 6) {
    const h = cands[k + 2], d = cands[k + 3], up = cands[k + 5] > 0;
    const [hMin, dMin, dMax] = up
      ? [p.kno_min_height, p.kno_min_diameter, p.kno_max_diameter]
      : [p.dep_min_depth, p.dep_min_diameter, p.dep_max_diameter];
    if (d < dMin - eps || d > dMax * 1.05 + eps || h < hMin - eps || cands[k + 4] < 0.8 * hMin - eps) continue;
    out[up ? 109 : steepSides(h, d) ? 112 : 111].push(cands[k], cands[k + 1]);
  }
  return out;
}

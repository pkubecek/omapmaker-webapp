/**
 * Skály podle sklonu terénu (vectorize_rocks v backend/app/core/processor.py).
 * Rozšíření o ROCK_GROW_M dělá až kreslení tloušťkou obrysu.
 */
import { LineBuffer, outlines } from './grid.js';

// server rozšiřuje o 0,4 m a pak zaplňuje zářezy; zbytek vyrovnává vyhlazení obrysu
export const ROCK_GROW_M = 0.65;
const MIN_AREA_M2 = 2.5;

/** Buňky se sklonem od nejmenšího nastavitelného — většina mapy je tím z výpočtu venku. */
export function steepCells(slope) {
  let n = 0;
  for (let k = 0; k < slope.length; k++) if (slope[k]) n++;
  const cells = new Int32Array(n);
  for (let k = 0, m = 0; k < slope.length; k++) if (slope[k]) cells[m++] = k;
  return cells;
}

/** work: { g, visited } — nuly ve velikosti mřížky, po výpočtu se zase vynulují. */
export function rockAreas(slope, steep, head, threshold, work) {
  const { nx, ny, step, q } = head.slope, limit = threshold / q;
  const { g, visited } = work;
  let n = 0;
  const cells = new Int32Array(steep.length);
  for (let c = 0; c < steep.length; c++) if (slope[steep[c]] > limit) { g[steep[c]] = 1; cells[n++] = steep[c]; }
  // malé skupinky pryč: 1 = nenavštívená, 2 = ponechaná, 0 = nic
  const stack = new Int32Array(n), minCells = MIN_AREA_M2 / (step * step);
  for (let c = 0; c < n; c++) {
    if (g[cells[c]] !== 1) continue;
    let top = 1, read = 0;
    stack[0] = cells[c]; g[cells[c]] = 2;
    while (read < top) {
      const k = stack[read++], j = k % ny, i = (k - j) / ny;
      if (j && g[k - 1] === 1) { g[k - 1] = 2; stack[top++] = k - 1; }
      if (j < ny - 1 && g[k + 1] === 1) { g[k + 1] = 2; stack[top++] = k + 1; }
      if (i && g[k - ny] === 1) { g[k - ny] = 2; stack[top++] = k - ny; }
      if (i < nx - 1 && g[k + ny] === 1) { g[k + ny] = 2; stack[top++] = k + ny; }
    }
    if (top < minCells) for (let s = 0; s < top; s++) g[stack[s]] = 0;
  }
  const lines = new LineBuffer();
  outlines(g, nx, ny, step, 2, cells.subarray(0, n), visited, lines);
  for (let c = 0; c < n; c++) { g[cells[c]] = 0; visited[cells[c]] = 0; }
  return lines.done();
}

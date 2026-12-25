/**
 * Třídy porostu z mřížky výšek. Postup je stejný jako classify_vegetation na
 * serveru (backend/app/core/processor.py): třídy podle hranic, bez úzkých pásů,
 * malé plošky k největšímu sousedovi, obrys. Měnit se musí obojí.
 */
import { LineBuffer, outlines, pyRound } from './grid.js';

const MIN_WIDTH_MM = 0.4, MIN_AREA_MM2 = 1.0, MIN_LONELY_MM2 = 0.5;
// třída → znak: paseka, louka, boj, chůze, pomalý běh, les
export const VEG_CODES = [null, '403', '401', '410', '408', '406', '405'];

export function classify(veg, forest, v, bins) {
  const lut = new Uint8Array(256);
  for (let q = 0; q < 256; q++) lut[q] = 2 + bins.filter((b) => b <= q * v.q).length;
  lut[v.nodata] = 0;
  const g = new Uint8Array(veg.length);
  for (let k = 0; k < veg.length; k++) {
    const c = lut[veg[k]];
    g[k] = c === 2 && forest && forest[k] ? 1 : c;
  }
  return g;
}

/** Nechá jen buňky, které jdou pokrýt čtvercem (2r + 1)² jedné třídy. */
export function openClasses(g, nx, ny, r) {
  const w = 2 * r + 1, run = new Uint8Array(g.length), core = new Uint8Array(g.length);
  // délka stejné třídy směrem dolů (j), pak počet dost dlouhých řad vedle sebe (i)
  for (let i = 0, k = 0; i < nx; i++) {
    for (let j = 0, n = 0; j < ny; j++, k++) {
      n = j && g[k] === g[k - 1] ? n + 1 : 1;
      run[k] = n >= w ? 1 : 0;
    }
  }
  const count = new Int32Array(ny), up = new Int32Array(ny);
  const corner = new Uint8Array(g.length);            // pravý horní roh čtverce
  for (let i = 0; i < nx; i++) {
    for (let j = 0, k = i * ny; j < ny; j++, k++) {
      count[j] = !run[k] || !g[k] ? 0 : i && g[k - ny] === g[k] ? count[j] + 1 : 1;
      corner[k] = count[j] >= w ? 1 : 0;
    }
  }
  // rozprostřít každý roh zpět přes celý čtverec
  for (let i = nx - 1; i >= 0; i--) {
    for (let j = 0; j < ny; j++) up[j] = corner[i * ny + j] ? w : Math.max(0, up[j] - 1);
    for (let j = ny - 1, n = 0; j >= 0; j--) {
      n = up[j] ? w : n > 0 ? n - 1 : 0;
      if (n) core[i * ny + j] = g[i * ny + j];
    }
  }
  return core;
}

/** Prázdné buňky (mimo místa bez dat) dostanou třídu nejbližší vyplněné. */
export function fillNearest(core, g, nx, ny) {
  const INF = 1e9, near = new Int32Array(core.length);   // nejbližší vyplněné j ve stejném řádku i
  for (let i = 0; i < nx; i++) {
    const s = i * ny;
    for (let j = 0, last = -INF; j < ny; j++) { if (core[s + j]) last = j; near[s + j] = last; }
    for (let j = ny - 1, last = INF; j >= 0; j--) {
      if (core[s + j]) last = j;
      if (last - j < j - near[s + j]) near[s + j] = last;
    }
  }
  const out = core.slice();
  for (let i = 0; i < nx; i++) {
    for (let j = 0, k = i * ny; j < ny; j++, k++) {
      if (core[k] || !g[k]) continue;
      // řádky po dvojicích od nejbližšího, dokud můžou být blíž než nález
      let best = INF, at = -1;
      for (let d = 0; d * d < best && d < nx; d++) {
        for (let side = d ? -1 : 1; side <= 1; side += 2) {
          const a = i + side * d;
          if (a < 0 || a >= nx) continue;
          const b = near[a * ny + j], dj = b - j, dist = d * d + dj * dj;
          if (b >= 0 && b < ny && dist < best) { best = dist; at = a * ny + b; }
        }
      }
      if (at >= 0) out[k] = core[at];
    }
  }
  return out;
}

/** Plošky menší než minCells přidá k největšímu sousedovi (jako GDAL sieve). */
export function sieve(g, nx, ny, minCells, minLonely) {
  const id = new Int32Array(g.length);
  const parent = [0];
  const find = (a) => { while (parent[a] !== a) { parent[a] = parent[parent[a]]; a = parent[a]; } return a; };
  for (let i = 0, k = 0; i < nx; i++) {
    for (let j = 0; j < ny; j++, k++) {
      const c = g[k];
      if (!c) continue;
      const a = j && g[k - 1] === c ? id[k - 1] : 0, b = i && g[k - ny] === c ? id[k - ny] : 0;
      if (a && b && a !== b) {
        const ra = find(a), rb = find(b), r = Math.min(ra, rb);
        parent[Math.max(ra, rb)] = r;
        id[k] = r;
      } else if (a || b) id[k] = a || b;
      else { id[k] = parent.length; parent.push(parent.length); }
    }
  }
  const n = parent.length, root = new Int32Array(n), size = new Int32Array(n), cls = new Uint8Array(n);
  for (let a = 1; a < n; a++) root[a] = find(a);
  for (let k = 0; k < g.length; k++) {
    if (!g[k]) continue;
    const r = (id[k] = root[id[k]]);
    size[r]++; cls[r] = g[k];
  }
  const biggest = new Int32Array(n);
  const touch = (a, b) => {
    if (a === b || !a || !b) return;
    if (size[b] > size[biggest[a]]) biggest[a] = b;
    if (size[a] > size[biggest[b]]) biggest[b] = a;
  };
  for (let i = 0, k = 0; i < nx; i++) {
    for (let j = 0; j < ny; j++, k++) {
      if (j) touch(id[k], id[k - 1]);
      if (i) touch(id[k], id[k - ny]);
    }
  }
  const final = new Uint8Array(n), total = size.slice();
  for (let a = 1; a < n; a++) {
    if (!size[a]) continue;
    let to = a;
    const seen = new Set();
    while (to && size[to] < minCells && !seen.has(to)) { seen.add(to); to = biggest[to]; }
    if (to && size[to] >= minCells) final[a] = cls[to];
    else final[a] = total[a] >= minLonely ? cls[a] : 0;
  }
  const out = new Uint8Array(g.length);
  for (let k = 0; k < g.length; k++) out[k] = final[id[k]];
  return out;
}

/** Hotové třídy v mřížce, bez obrysů (zvlášť kvůli porovnání se serverem). */
export function vegetationClasses(veg, forest, head, bins) {
  const v = head.vegetation, mm = head.norm_scale / 1000;
  const g = classify(veg, forest, v, bins);
  const core = openClasses(g, v.nx, v.ny, Math.max(1, pyRound(MIN_WIDTH_MM * mm / v.step / 2)));
  const cells = (mm2) => Math.floor(mm2 * mm * mm / (v.step * v.step));
  return sieve(fillNearest(core, g, v.nx, v.ny), v.nx, v.ny, cells(MIN_AREA_MM2), cells(MIN_LONELY_MM2));
}

/** Vrací { kód znaku: { pts, ends } }. */
export function vegetationAreas(veg, forest, head, bins) {
  const v = head.vegetation, g = vegetationClasses(veg, forest, head, bins);
  const visited = new Uint8Array(g.length), out = {};
  for (let c = 1; c < VEG_CODES.length; c++) {
    const lines = new LineBuffer();
    outlines(g, v.nx, v.ny, v.step, c, null, visited, lines);
    if (lines.ends.length) out[VEG_CODES[c]] = lines.done();
  }
  return out;
}

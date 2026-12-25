/**
 * Skály z terénu: věže a bloky (206) jako půdorys, srázy (201, nízké 202) jako
 * čáry se spádem vpravo. Pravidla i čísla jsou stejná jako na serveru
 * (backend/app/core/rocks.py) — měnit se musí obojí.
 *
 * Počítá se po čtvercích CORE × CORE s přesahem MARGIN a jen tam, kde je strmo.
 */
import { LineBuffer, outlines, readBlob } from './grid.js';
import { smooth as gauss } from './contours.js';

const CORE = 256, MARGIN = 80;
const MIN_THRESHOLD = 20;
const TOWER_MIN_H = 3, SLOT_MIN_H = 2, GAP_MM = 0.3, WALL_TOL_DEG = 9, LEAK_CELLS = 6;
const RING_LOWER = 0.8, RING_WALL = 0.6, COHERENCE = 0.75;
const LEAK_SHARE = 0.35, CITY_R = 24, CITY_SHARE = 0.08, LOOSE_SHARE = 0.15, ONE_SIDE = 0.55;
const TOP_MAX = 900, YARD_CELLS = 40, CITY_LOWER = 0.55, CITY_WALL = 0.5;
const CLIFF_MIN_MM = 0.6, CLIFF_MIN_H = 1, SPUR_MM = 0.45, SEARCH = 12;

const blur = (a, nx, ny, sigma) => gauss(a, nx, ny, 0.5, sigma);

/** Výšky (Uint16, 0 = bez dat) a čtverce, ve kterých je co počítat. */
export async function readRocks(body, r) {
  const v = await readBlob(body, r.data), { nx, ny } = r;
  for (let i = 0, k = 0; i < nx; i++) {
    for (let j = 0; j < ny; j++, k++) {            // modulo 65536 zařídí typ pole
      if (j) v[k] += v[k - 1];
      if (i) v[k] += v[k - ny];
      if (i && j) v[k] -= v[k - ny - 1];
    }
  }
  const lim = (Math.tan(MIN_THRESHOLD * Math.PI / 180) / r.q) ** 2, blocks = [];
  for (let bi = 0; bi < nx; bi += CORE) {
    for (let bj = 0; bj < ny; bj += CORE) {
      const i1 = Math.min(nx - 1, bi + CORE), j1 = Math.min(ny - 1, bj + CORE);
      let found = false;
      for (let i = Math.max(1, bi); i < i1 && !found; i++) {
        for (let j = Math.max(1, bj), k = i * ny + j; j < j1; j++, k++) {
          if (!v[k] || !v[k - 1] || !v[k + 1] || !v[k - ny] || !v[k + ny]) continue;
          const a = (v[k + ny] - v[k - ny]) / 2, b = (v[k + 1] - v[k - 1]) / 2;
          if (a * a + b * b > lim) { found = true; break; }
        }
      }
      if (found) blocks.push({ bi, bj });
    }
  }
  return { v, blocks };
}

// --- základní operace na mřížce n × m ---------------------------------------

function square(z, n, m, r, max) {
  const t = new Float32Array(z.length), o = new Float32Array(z.length);
  const pick = max ? (a, b) => (b > a ? b : a) : (a, b) => (b < a ? b : a);
  for (let i = 0; i < n; i++) {
    for (let j = 0; j < m; j++) {
      const s = i * m, a = Math.max(0, j - r), b = Math.min(m - 1, j + r);
      let e = z[s + a];
      for (let q = a + 1; q <= b; q++) e = pick(e, z[s + q]);
      t[s + j] = e;
    }
  }
  for (let i = 0; i < n; i++) {
    const a = Math.max(0, i - r), b = Math.min(n - 1, i + r), s = i * m;
    for (let j = 0; j < m; j++) o[s + j] = t[a * m + j];
    for (let q = a + 1; q <= b; q++) for (let j = 0, k = q * m; j < m; j++, k++) o[s + j] = pick(o[s + j], t[k]);
  }
  return o;
}

function octagon(z, n, m, sq, cross, max) {
  let a = square(z, n, m, sq, max), b = new Float32Array(z.length);
  const f = max ? Math.max : Math.min;
  for (let c = 0; c < cross; c++) {
    for (let i = 0, k = 0; i < n; i++) {
      for (let j = 0; j < m; j++, k++) {
        b[k] = f(a[k], j ? a[k - 1] : a[k], j < m - 1 ? a[k + 1] : a[k], i ? a[k - m] : a[k], i < n - 1 ? a[k + m] : a[k]);
      }
    }
    [a, b] = [b, a];
  }
  return a;
}

/** Zvětšení (value 1) nebo zmenšení (value 0) masky křížem; za okrajem je 0. */
function spread(g, n, m, times, value) {
  let a = g;
  for (let t = 0; t < times; t++) {
    const b = a.slice();
    for (let i = 0, k = 0; i < n; i++) {
      for (let j = 0; j < m; j++, k++) {
        if (a[k] === value) continue;
        if ((j ? a[k - 1] : 0) === value || (j < m - 1 ? a[k + 1] : 0) === value
          || (i ? a[k - m] : 0) === value || (i < n - 1 ? a[k + m] : 0) === value) b[k] = value;
      }
    }
    a = b;
  }
  return a;
}
const dilate = (g, n, m, times = 1) => spread(g, n, m, times, 1);
const erode = (g, n, m, times = 1) => spread(g, n, m, times, 0);
const open = (g, n, m) => dilate(erode(g, n, m), n, m);

/** Souvislé skupiny buněk: visit(buňky). */
function eachGroup(g, n, m, eight, visit) {
  const seen = new Uint8Array(g.length), stack = new Int32Array(g.length);
  for (let s = 0; s < g.length; s++) {
    if (!g[s] || seen[s]) continue;
    let top = 1;
    stack[0] = s; seen[s] = 1;
    for (let r = 0; r < top; r++) {
      const k = stack[r], j = k % m, i = (k - j) / m;
      for (let a = -1; a <= 1; a++) {
        for (let b = -1; b <= 1; b++) {
          if ((a === 0 && b === 0) || (!eight && a && b)) continue;
          if (i + a < 0 || i + a >= n || j + b < 0 || j + b >= m) continue;
          const q = k + a * m + b;
          if (g[q] && !seen[q]) { seen[q] = 1; stack[top++] = q; }
        }
      }
    }
    visit(stack.subarray(0, top));
  }
}

function dropSmall(g, n, m, cells, eight = false) {
  const o = g.slice();
  eachGroup(g, n, m, eight, (c) => { if (c.length <= cells) for (let r = 0; r < c.length; r++) o[c[r]] = 0; });
  return o;
}

const not = (g) => g.map((v) => (v ? 0 : 1));

function fillHoles(g, n, m) {
  const o = g.slice();
  eachGroup(not(g), n, m, false, (c) => {
    for (let r = 0; r < c.length; r++) {
      const j = c[r] % m, i = (c[r] - j) / m;
      if (!i || !j || i === n - 1 || j === m - 1) return;
    }
    for (let r = 0; r < c.length; r++) o[c[r]] = 1;
  });
  return o;
}

/** Kostra masky (Zhang, Suen 1984). */
function skeleton(g, n, m) {
  const o = g.slice();
  for (let i = 0; i < n; i++) o[i * m] = o[i * m + m - 1] = 0;
  for (let j = 0; j < m; j++) o[j] = o[(n - 1) * m + j] = 0;
  let cells = [];
  for (let k = 0; k < o.length; k++) if (o[k]) cells.push(k);
  for (let changed = true; changed;) {
    changed = false;
    for (let pass = 0; pass < 2; pass++) {
      const gone = [];
      for (const k of cells) {
        const p2 = o[k - m], p3 = o[k - m + 1], p4 = o[k + 1], p5 = o[k + m + 1];
        const p6 = o[k + m], p7 = o[k + m - 1], p8 = o[k - 1], p9 = o[k - m - 1];
        const b = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9;
        if (b < 2 || b > 6) continue;
        const a = (!p2 & p3) + (!p3 & p4) + (!p4 & p5) + (!p5 & p6) + (!p6 & p7) + (!p7 & p8) + (!p8 & p9) + (!p9 & p2);
        if (a !== 1) continue;
        if (pass === 0 ? (p2 & p4 & p6) || (p4 & p6 & p8) : (p2 & p4 & p8) || (p2 & p6 & p8)) continue;
        gone.push(k);
      }
      if (gone.length) {
        changed = true;
        for (const k of gone) o[k] = 0;
        cells = cells.filter((k) => o[k]);
      }
    }
  }
  return o;
}

/** Místa bez dat dostanou výšku od nejbližších platných, ať u nich nevznikne propast. */
function fillNearest(z, nodata, n, m) {
  const empty = nodata.slice(), queue = new Int32Array(z.length);
  let end = 0;
  for (let k = 0; k < z.length; k++) if (!empty[k]) queue[end++] = k;
  for (let r = 0; r < end; r++) {
    const k = queue[r], j = k % m, i = (k - j) / m;
    const give = (q) => { if (empty[q]) { empty[q] = 0; z[q] = z[k]; queue[end++] = q; } };
    if (j) give(k - 1); if (j < m - 1) give(k + 1);
    if (i) give(k - m); if (i < n - 1) give(k + m);
  }
}

// --- čtverec: co nezávisí na nastaveném sklonu --------------------------------

function prepare(data, r, mm, { bi, bj }) {
  const i0 = Math.max(0, bi - MARGIN), i1 = Math.min(r.nx, bi + CORE + MARGIN);
  const j0 = Math.max(0, bj - MARGIN), j1 = Math.min(r.ny, bj + CORE + MARGIN);
  const n = i1 - i0, m = j1 - j0;
  let z = new Float32Array(n * m), nodata = new Uint8Array(n * m), holes = false;
  for (let i = 0, k = 0; i < n; i++) {
    for (let j = 0; j < m; j++, k++) {
      const q = data.v[(i + i0) * r.ny + j + j0];
      if (q) z[k] = q * r.q; else { nodata[k] = 1; holes = true; }
    }
  }
  if (holes) fillNearest(z, nodata, n, m);
  z = blur(z, n, m, 0.6);
  const gx = new Float32Array(n * m), gy = new Float32Array(n * m), len = new Float32Array(n * m), slope = new Float32Array(n * m);
  if (holes) nodata = dilate(nodata, n, m, 4);
  for (let i = 0, k = 0; i < n; i++) {
    for (let j = 0; j < m; j++, k++) {
      gx[k] = i === 0 ? z[k + m] - z[k] : i === n - 1 ? z[k] - z[k - m] : (z[k + m] - z[k - m]) / 2;
      gy[k] = j === 0 ? z[k + 1] - z[k] : j === m - 1 ? z[k] - z[k - 1] : (z[k + 1] - z[k - 1]) / 2;
      len[k] = Math.hypot(gx[k], gy[k]);
      const I = i + i0, J = j + j0;
      slope[k] = nodata[k] || I < 2 || J < 2 || I > r.nx - 3 || J > r.ny - 3 ? 0 : Math.atan(len[k]) * 180 / Math.PI;
    }
  }
  const sx = blur(gx, n, m, 2), sy = blur(gy, n, m, 2), sl = blur(len, n, m, 2);
  const oneWay = new Uint8Array(n * m);
  for (let k = 0; k < z.length; k++) oneWay[k] = Math.hypot(sx[k], sy[k]) / (sl[k] + 1e-6) > COHERENCE ? 1 : 0;

  // co vyčnívá nad dno, bez úzkých hlubokých uliček
  const floor = octagon(octagon(z, n, m, 12, 8, false), n, m, 12, 8, true);
  const lid = octagon(octagon(z, n, m, 2, 2, true), n, m, 2, 2, false);
  let high = new Uint8Array(n * m), yard = new Uint8Array(n * m), any = false;
  const slot = new Uint8Array(n * m);
  for (let k = 0; k < z.length; k++) {
    if (z[k] - floor[k] > TOWER_MIN_H) { high[k] = 1; any = true; }
    if (z[k] - floor[k] < 1) yard[k] = 1;
    if (lid[k] - z[k] > SLOT_MIN_H) slot[k] = 1;
  }
  let passage = null;
  if (any) {
    passage = slot.slice();
    const middle = skeleton(dropSmall(slot, n, m, 8, true), n, m), R = GAP_MM * mm / 2 + 0.5, d = Math.floor(R);
    for (let i = 0, k = 0; i < n; i++) {
      for (let j = 0; j < m; j++, k++) {
        if (!middle[k]) continue;
        for (let a = Math.max(-d, -i); a <= d && i + a < n; a++) {
          for (let b = Math.max(-d, -j); b <= d && j + b < m; b++) if (a * a + b * b <= R * R) passage[k + a * m + b] = 1;
        }
      }
    }
    for (let k = 0; k < high.length; k++) if (passage[k]) high[k] = 0;
    high = fillHoles(open(high, n, m), n, m);
    yard = dropSmall(yard, n, m, YARD_CELLS);              // dvorek uvnitř bloku leží na dně
  }
  return { n, m, i0, j0, z, gx, gy, len, slope, oneWay, high: any ? high : null, passage, yard };
}

// --- věže ----------------------------------------------------------------------

/** Průměr v okolí CITY_R buněk (za okrajem 0). */
function boxMean(v, n, m) {
  const t = new Float64Array(v.length), o = new Float64Array(v.length), w = 2 * CITY_R + 1;
  for (let i = 0; i < n; i++) {
    let sum = 0;
    for (let j = 0; j < CITY_R; j++) sum += v[i * m + j] || 0;
    for (let j = 0, k = i * m; j < m; j++, k++) {
      if (j + CITY_R < m) sum += v[k + CITY_R];
      if (j > CITY_R) sum -= v[k - CITY_R - 1];
      t[k] = sum / w;
    }
  }
  for (let j = 0; j < m; j++) {
    let sum = 0;
    for (let i = 0; i < CITY_R; i++) sum += t[i * m + j] || 0;
    for (let i = 0, k = j; i < n; i++, k += m) {
      if (i + CITY_R < n) sum += t[k + CITY_R * m];
      if (i > CITY_R) sum -= t[k - (CITY_R + 1) * m];
      o[k] = sum / w;
    }
  }
  return o;
}

/** Bloky z vyvýšených míst, které mají dost volného okolí a stěn. */
function findBlocks(b, wall, nearSteep, mm, leakShare, minLower, minWall) {
  const { n, m, z, passage } = b, out = new Uint8Array(n * m);
  let g = b.high.slice();
  const around = not(g);
  for (let k = 0; k < g.length; k++) if (passage[k]) around[k] = 0;
  const nearEdge = dilate(around, n, m, 2), flat = new Uint8Array(n * m), outside = new Uint8Array(n * m);
  for (let k = 0; k < g.length; k++) flat[k] = g[k] && !wall[k] ? 1 : 0;
  const core = erode(flat, n, m, 2);
  eachGroup(flat, n, m, false, (c) => {
    let leak = 0, edge = 0;
    for (let r = 0; r < c.length; r++) { if (nearEdge[c[r]]) leak++; if (!core[c[r]]) edge++; }
    if (leak > LEAK_CELLS && leak > leakShare * edge) for (let r = 0; r < c.length; r++) outside[c[r]] = 1;
  });
  const cut = open(outside, n, m);
  for (let k = 0; k < g.length; k++) if (cut[k]) g[k] = 0;
  g = fillHoles(open(g, n, m), n, m);

  const minCells = 0.6 * (0.4 * mm) ** 2;
  eachGroup(g, n, m, false, (c) => {
    if (c.length < minCells) return;
    const zs = new Float32Array(c.length);
    const mark = new Map();                            // 0 = uvnitř, 1–3 = vzdálenost okolí
    let front = [], edge = 0, edgeWall = 0;
    for (let r = 0; r < c.length; r++) { zs[r] = z[c[r]]; mark.set(c[r], 0); front.push(c[r]); }
    const near = (k, fn) => {
      const j = k % m, i = (k - j) / m;
      if (j) fn(k - 1); if (j < m - 1) fn(k + 1);
      if (i) fn(k - m); if (i < n - 1) fn(k + m);
    };
    for (let r = 0; r < c.length; r++) {
      let border = false, count = 0;
      near(c[r], (q) => { count++; if (mark.get(q) !== 0) border = true; });
      if (border || count < 4) { edge++; edgeWall += nearSteep[c[r]]; }
    }
    zs.sort();
    const at = 0.75 * (zs.length - 1), f = Math.floor(at);
    const level = zs[f] + (at - f) * (zs[Math.min(f + 1, zs.length - 1)] - zs[f]) - 0.8 * TOWER_MIN_H;
    let ring = 0, lower = 0;
    for (let d = 1; d <= 3; d++) {
      const next = [];
      for (const k of front) near(k, (q) => { if (!mark.has(q)) { mark.set(q, d); next.push(q); } });
      if (d > 1) for (const q of next) { ring++; if (z[q] < level || passage[q]) lower++; }
      front = next;
    }
    if (ring && lower / ring >= minLower && edgeWall / edge >= minWall) {
      for (let r = 0; r < c.length; r++) out[c[r]] = 1;
    }
  });
  return out;
}

/** Skála kreslená plochou a kde je skalní město (stejně jako _towers na serveru). */
function findTowers(b, steep, threshold, mm) {
  const { n, m, z, gx, gy, len, slope, passage, yard } = b, N = n * m;
  if (!b.high) return { towers: new Uint8Array(N), city: new Uint8Array(N) };
  let wall = new Uint8Array(N);
  for (let k = 0; k < N; k++) if (slope[k] > threshold - WALL_TOL_DEG) wall[k] = 1;
  wall = dilate(wall, n, m);
  const nearSteep = dilate(steep, n, m, 2);
  const towers = findBlocks(b, wall, nearSteep, mm, 0, RING_LOWER, RING_WALL);
  const loose = findBlocks(b, wall, nearSteep, mm, LEAK_SHARE, CITY_LOWER, CITY_WALL);
  for (let k = 0; k < N; k++) if (yard[k]) towers[k] = loose[k] = 0;
  const only = (v) => boxMean(v.map((q, k) => (steep[k] ? q : 0)), n, m);
  const share = boxMean(towers, n, m), share2 = boxMean(loose, n, m), sx = only(gx), sy = only(gy), sl = only(len);
  const city = new Uint8Array(N);
  let any = false;
  for (let k = 0; k < N; k++) {
    if (share[k] > CITY_SHARE || (share2[k] > LOOSE_SHARE && Math.hypot(sx[k], sy[k]) / (sl[k] + 1e-6) < ONE_SIDE)) {
      city[k] = 1; any = true;
    }
  }
  if (!any) return { towers, city };

  let rock = new Uint8Array(N), far = new Uint8Array(N);
  for (let k = 0; k < N; k++) if (city[k] && loose[k] && !passage[k]) towers[k] = 1;
  const foot = dilate(towers, n, m, 3);                  // pata věže k ní už nepatří
  for (let k = 0; k < N; k++) far[k] = steep[k] && city[k] && !passage[k] && !foot[k] ? 1 : 0;
  far = dilate(dropSmall(far, n, m, 12), n, m, 3);
  for (let k = 0; k < N; k++) rock[k] = towers[k] || (far[k] && steep[k] && city[k] && !passage[k]) ? 1 : 0;
  rock = erode(dilate(rock, n, m), n, m);
  for (let k = 0; k < N; k++) if (passage[k] && !towers[k]) rock[k] = 0;
  rock = open(rock, n, m);
  for (let k = 0; k < N; k++) if (towers[k]) rock[k] = 1;
  // plošky obklopené stěnami; dolík mezi nimi zůstane volný
  const holes = fillHoles(rock, n, m), tops = [];
  for (let k = 0; k < N; k++) if (rock[k] || passage[k]) holes[k] = 0;
  eachGroup(holes, n, m, false, (c) => {
    if (c.length > TOP_MAX) return;
    const seen = new Set(c), cells = Array.from(c);
    let top = 0, ring = 0, count = 0, front = cells;
    for (const k of cells) top += z[k];
    for (let d = 0; d < 2; d++) {
      const next = [];
      for (const k of front) {
        const j = k % m, i = (k - j) / m;
        for (const q of [j ? k - 1 : -1, j < m - 1 ? k + 1 : -1, i ? k - m : -1, i < n - 1 ? k + m : -1]) {
          if (q >= 0 && !seen.has(q)) { seen.add(q); next.push(q); if (rock[q]) { ring += z[q]; count++; } }
        }
      }
      front = next;
    }
    if (count && top / cells.length > ring / count) tops.push(cells);
  });
  tops.forEach((c) => c.forEach((k) => { rock[k] = 1; }));
  rock = not(dropSmall(not(rock), n, m, (GAP_MM * mm) ** 2));      // díry, které nejde nakreslit
  return { towers: dropSmall(rock, n, m, 0.6 * (0.4 * mm) ** 2), city };
}

// --- srázy ---------------------------------------------------------------------

const N8 = [[-1, 0], [0, -1], [0, 1], [1, 0], [-1, -1], [-1, 1], [1, -1], [1, 1]];

function segments(sk, cells, m) {
  const links = new Map();
  for (const k of cells) {
    if (!sk[k]) continue;
    const l = [];
    for (const [a, b] of N8) {
      if (sk[k + a * m + b] && !(a && b && (sk[k + a * m] || sk[k + b]))) l.push(k + a * m + b);
    }
    links.set(k, l);
  }
  const segs = [], seen = new Set(), used = new Set();
  const follow = (path, stop) => {
    while (!stop(path[path.length - 1])) {
      const [a, b] = links.get(path[path.length - 1]);
      path.push(a === path[path.length - 2] ? b : a);
    }
    path.forEach((k) => used.add(k));
    segs.push(path);
  };
  for (const [k, l] of links) {
    if (l.length === 2) continue;
    used.add(k);
    for (const q of l) {
      if (seen.has(`${k},${q}`)) continue;
      const path = [k, q];
      follow(path, (e) => links.get(e).length !== 2);
      seen.add(`${path[path.length - 1]},${path[path.length - 2]}`);
    }
  }
  for (const [k, l] of links) if (!used.has(k)) follow([k, l[0]], (e) => e === k);
  return { links, segs };
}

function heading(seg, end, m) {
  const s = end ? seg.length - 1 : 0, e = Math.min(6, seg.length - 1);
  const a = seg[s], b = seg[end ? s - e : e];
  const x = Math.floor(b / m) - Math.floor(a / m), y = b % m - a % m, d = Math.hypot(x, y) || 1;
  return [x / d, y / d];
}

/** V křižovatkách spojí vždy dva nejpřímější úseky do jedné čáry. */
function join(segs, m) {
  const at = new Map(), link = new Map();
  const id = (i, end) => 2 * i + end;
  segs.forEach((s, i) => {
    if (s[0] === s[s.length - 1]) return;
    [0, 1].forEach((end) => {
      const k = end ? s[s.length - 1] : s[0];
      if (!at.has(k)) at.set(k, []);
      at.get(k).push([i, end]);
    });
  });
  at.forEach((ends) => {
    const pairs = [];
    for (let a = 0; a < ends.length; a++) {
      for (let b = a + 1; b < ends.length; b++) {
        const u = heading(segs[ends[a][0]], ends[a][1], m), v = heading(segs[ends[b][0]], ends[b][1], m);
        const c = u[0] * v[0] + u[1] * v[1];
        if (c < -0.3) pairs.push([c, id(...ends[a]), id(...ends[b])]);
      }
    }
    pairs.sort((p, q) => p[0] - q[0]).forEach(([, a, b]) => {
      if (!link.has(a) && !link.has(b)) { link.set(a, b); link.set(b, a); }
    });
  });
  const used = new Set(), out = [];
  const walk = (i, start) => {
    const line = [];
    while (!used.has(i)) {
      used.add(i);
      const s = start ? segs[i].slice().reverse() : segs[i];
      for (let q = line.length ? 1 : 0; q < s.length; q++) line.push(s[q]);
      const next = link.get(id(i, 1 - start));
      if (next === undefined) break;
      i = next >> 1; start = next & 1;
    }
    out.push(line);
  };
  segs.forEach((_, i) => [0, 1].forEach((end) => { if (!used.has(i) && !link.has(id(i, end))) walk(i, end); }));
  segs.forEach((_, i) => { if (!used.has(i)) walk(i, 0); });
  return out;
}

function blur1(a, sigma, closed) {
  const r = Math.floor(4 * sigma + 0.5), n = a.length, o = new Float64Array(n);
  let sum = 0;
  const w = [];
  for (let d = -r; d <= r; d++) sum += (w[d + r] = Math.exp(-d * d / (2 * sigma * sigma)));
  for (let i = 0; i < n; i++) {
    let v = 0;
    for (let d = -r; d <= r; d++) {
      const q = closed ? (((i + d) % n) + n) % n : Math.min(n - 1, Math.max(0, i + d));
      v += w[d + r] * a[q];
    }
    o[i] = v / sum;
  }
  return o;
}

const median = (a) => {
  const s = Float64Array.from(a).sort(), h = s.length >> 1;
  return s.length % 2 ? s[h] : (s[h - 1] + s[h]) / 2;
};

function cliffs(b, mask, towers, mm, high, core, out) {
  const { n, m, z, gx, gy } = b, cells = [];
  const sk = skeleton(mask, n, m);
  for (let k = 0; k < sk.length; k++) if (sk[k]) cells.push(k);
  if (!cells.length) return;
  for (let t = 0; t < 3; t++) {                         // krátké výrůstky pryč
    const { links, segs } = segments(sk, cells, m);
    const spurs = segs.filter((s) => s.length < SPUR_MM * mm
      && (links.get(s[0]).length === 1) !== (links.get(s[s.length - 1]).length === 1));
    if (!spurs.length) break;
    spurs.forEach((s) => s.forEach((k) => { if (links.get(k).length <= 2) sk[k] = 0; }));
  }
  const keepOff = dilate(towers, n, m, Math.max(1, Math.round(0.12 * mm)));
  const at = (a, x, y) => {
    x = Math.min(n - 1, Math.max(0, x)); y = Math.min(m - 1, Math.max(0, y));
    const i = Math.min(n - 2, Math.floor(x)), j = Math.min(m - 2, Math.floor(y)), u = x - i, v = y - j, k = i * m + j;
    return (1 - u) * ((1 - v) * a[k] + v * a[k + 1]) + u * ((1 - v) * a[k + m] + v * a[k + m + 1]);
  };
  const steps = 4 * SEARCH, half = 2 * SEARCH;
  for (const seg of join(segments(sk, cells, m).segs, m)) {
    if (seg.length < 4) continue;
    const closed = seg[0] === seg[seg.length - 1], pts = closed ? seg.slice(0, -1) : seg, N = pts.length;
    let x = blur1(pts.map((k) => Math.floor(k / m)), 2, closed), y = blur1(pts.map((k) => k % m), 2, closed);
    let ux = new Float64Array(N), uy = new Float64Array(N);
    const unit = () => { for (let p = 0; p < N; p++) { const d = Math.hypot(ux[p], uy[p]) + 1e-6; ux[p] /= d; uy[p] /= d; } };
    for (let p = 0; p < N; p++) { ux[p] = at(gx, x[p], y[p]); uy[p] = at(gy, x[p], y[p]); }
    unit(); ux = blur1(ux, 3, closed); uy = blur1(uy, 3, closed); unit();
    // řez po spádnici: kde strmý pás nahoře a dole končí
    let height = new Float64Array(N), shift = new Float64Array(N);
    for (let p = 0; p < N; p++) {
      const pos = (s) => [x[p] + ux[p] * (s - half) / 2, y[p] + uy[p] * (s - half) / 2];
      const steep = (s) => at(mask, ...pos(s)) > 0.5;
      let hi = half, lo = half;
      while (hi < steps && steep(hi)) hi++;
      while (lo > 0 && steep(lo)) lo--;
      height[p] = at(z, ...pos(Math.min(hi + 2, steps))) - at(z, ...pos(Math.max(lo - 2, 0)));
      shift[p] = 0.6 * (hi - half) / 2;
    }
    shift = blur1(shift, 3, closed);
    for (let p = 0; p < N; p++) { x[p] += ux[p] * shift[p]; y[p] += uy[p] * shift[p]; }
    x = Array.from(blur1(x, 1.5, closed)); y = Array.from(blur1(y, 1.5, closed));
    height = Array.from(height); ux = Array.from(ux); uy = Array.from(uy);
    if (closed) [x, y, height, ux, uy].forEach((a) => a.push(a[0]));
    const L = x.length;
    const side = median(x.map((_, p) => {               // nahoru má být vlevo
      const q = Math.min(L - 1, p + 1), s = Math.max(0, p - 1), f = 1 / (q - s);
      return f * ((x[q] - x[s]) * uy[p] - (y[q] - y[s]) * ux[p]);
    }));
    if (side < 0) [x, y, height].forEach((a) => a.reverse());
    for (let s = 0; s < L; s++) {
      const free = (p) => !keepOff[Math.min(n - 1, Math.max(0, Math.round(x[p]))) * m + Math.min(m - 1, Math.max(0, Math.round(y[p])))];
      if (!free(s)) continue;
      let e = s, length = 0;
      while (e + 1 < L && free(e + 1)) { e++; length += Math.hypot(x[e] - x[e - 1], y[e] - y[e - 1]); }
      const h = median(height.slice(s, e + 1));
      if (e > s && length >= CLIFF_MIN_MM * mm && h >= CLIFF_MIN_H) emit(x, y, s, e, core, h >= high ? out[201] : out[202]);
      s = e;
    }
  }
}

/** Část čáry uvnitř čtverce; o bod dál, ať na hranici nevznikne mezera. */
function emit(x, y, s, e, c, lines) {
  const inside = (p) => x[p] + c.i0 >= c.a0 && x[p] + c.i0 < c.a1 && y[p] + c.j0 >= c.b0 && y[p] + c.j0 < c.b1;
  for (let p = s; p <= e; p++) {
    if (!inside(p)) continue;
    const part = [];
    let q = p;
    for (; q <= e && inside(q); q++) part.push(x[q] + c.i0, y[q] + c.j0);
    if (q <= e) part.push(x[q] + c.i0, y[q] + c.j0);
    if (part.length >= 4) lines.add(Float32Array.from(part));
    p = q;
  }
}

/** Vrací funkci (práh sklonu) → { 201, 202, 206 }. */
export function rockModel(data, r, scale) {
  const sprint = scale <= 5000, mm = sprint ? scale / 1000 : 15, high = sprint ? 2 : 3;
  const mask206 = new Uint8Array(r.nx * r.ny), visited = new Uint8Array(r.nx * r.ny);
  return (threshold) => {
    const lines = { 201: new LineBuffer(), 202: new LineBuffer() }, area = new LineBuffer(), used = [];
    for (const block of data.blocks) {
      const b = block.ready || (block.ready = prepare(data, r, mm, block)), { n, m } = b;
      const steep = new Uint8Array(n * m);
      let any = false;
      for (let k = 0; k < steep.length; k++) if (b.slope[k] > threshold) { steep[k] = 1; any = true; }
      if (!any) continue;
      const { towers, city } = findTowers(b, steep, threshold, mm), around = dilate(towers, n, m, 3);
      let mask = steep;
      for (let k = 0; k < mask.length; k++) if (!b.oneWay[k] || around[k] || city[k]) mask[k] = 0;
      mask = dropSmall(erode(dilate(mask, n, m), n, m), n, m, 12);
      mask = not(dropSmall(not(mask), n, m, 60));
      for (let k = 0; k < mask.length; k++) if (towers[k]) mask[k] = 0;
      const core = { i0: b.i0, j0: b.j0, a0: block.bi, a1: block.bi + CORE, b0: block.bj, b1: block.bj + CORE };
      cliffs(b, mask, towers, mm, high, core, lines);
      for (let k = 0; k < towers.length; k++) {
        if (!towers[k]) continue;
        const j = k % m, i = (k - j) / m + b.i0, J = j + b.j0;
        if (i < core.a0 || i >= core.a1 || J < core.b0 || J >= core.b1) continue;
        mask206[i * r.ny + J] = 1;
        used.push(i * r.ny + J);
      }
    }
    used.sort((a, b) => a - b);
    outlines(mask206, r.nx, r.ny, 1, 1, used, visited, area);
    for (const k of used) { mask206[k] = 0; visited[k] = 0; }
    // střed buňky leží na bodu mřížky, obrys se počítá od jejího rohu
    for (let p = 0; p < area.n; p++) area.pts[p] -= 0.5;
    return { 201: lines[201].done(), 202: lines[202].done(), 206: area.done() };
  };
}

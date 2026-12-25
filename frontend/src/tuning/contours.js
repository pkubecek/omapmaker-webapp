/**
 * Vrstevnice 101, 102, 103 a spádovky z mřížky terénu. Pravidla i čísla jsou
 * stejná jako na serveru (backend/app/core/renderer.py) — měnit se musí obojí.
 */
import { LineBuffer } from './grid.js';

const MIN_CLOSED_MM = { base: 0.9, major: 0.9, minor: 1.1 };
const MIN_OPEN_FORM_LINE_MM = 4.2;
// pomocné vrstevnice; metry v terénu pro 1:15 000
const SHIFT_M = 8, SHIFT_KEEP_M = 3, MIN_GAP_M = 20, JOIN_M = 15, REACH_M = 60, RING_M = 150;
const SLOPE_MIN_DIAMETER_MM = 1.0;
const SERVER_PIXEL_M = 0.5;       // vyhlazení se zadává v bodech serverové mřížky

/** Gaussovo vyhlazení; sigma jako v nastavení aplikace. */
export function smooth(z, nx, ny, step, sigmaPx) {
  const sigma = sigmaPx * SERVER_PIXEL_M / step;
  const r = Math.floor(4 * sigma + 0.5);
  if (r < 1) return z;
  const w = new Float64Array(2 * r + 1);
  let sum = 0;
  for (let d = -r; d <= r; d++) sum += (w[d + r] = Math.exp(-d * d / (2 * sigma * sigma)));
  for (let d = 0; d <= 2 * r; d++) w[d] /= sum;
  const t = new Float32Array(nx * ny), o = new Float32Array(nx * ny);
  const row = new Float64Array(ny + 2 * r);
  for (let i = 0; i < nx; i++) {
    const s = i * ny;
    for (let j = -r; j < ny + r; j++) row[j + r] = z[s + (j < 0 ? 0 : j >= ny ? ny - 1 : j)];
    for (let j = 0; j < ny; j++) {
      let v = 0;
      for (let d = 0; d <= 2 * r; d++) v += w[d] * row[j + d];
      t[s + j] = v;
    }
  }
  const acc = new Float64Array(ny);
  for (let i = 0; i < nx; i++) {
    acc.fill(0);
    for (let d = -r; d <= r; d++) {
      const s = Math.min(nx - 1, Math.max(0, i + d)) * ny, f = w[d + r];
      for (let j = 0; j < ny; j++) acc[j] += f * t[s + j];
    }
    o.set(acc, i * ny);
  }
  return o;
}

/** Čáry výšek po násobcích `gap`: emit(číslo násobku, čára, uzavřená, [x0, x1, y0, y1]). */
export function traceLevels(z, valid, nx, ny, step, gap, emit) {
  let lo = Infinity, hi = -Infinity;
  for (let k = 0; k < z.length; k++) { if (z[k] < lo) lo = z[k]; if (z[k] > hi) hi = z[k]; }
  const L0 = Math.floor(lo / gap), nL = Math.floor(hi / gap) - L0 + 1;
  // Pásmo každého bodu; výška `l` protíná buňku, když je mezi pásmy jejích rohů.
  // Rozhoduje se jen podle pásem, aby se zaokrouhlení nikde nerozešlo.
  const band = new Int32Array(z.length);
  for (let k = 0; k < z.length; k++) band[k] = Math.floor(z[k] / gap) - L0;
  const start = new Int32Array(nL + 2);
  const each = (fn) => {
    for (let i = 0; i < nx - 1; i++) {
      for (let j = 0, k = i * ny; j < ny - 1; j++, k++) {
        const a = band[k], b = band[k + ny], c = band[k + ny + 1], d = band[k + 1];
        if (a === b && b === c && c === d) continue;
        if (valid && !(valid[k] && valid[k + ny] && valid[k + ny + 1] && valid[k + 1])) continue;
        const top = Math.max(a, b, c, d);
        for (let l = Math.min(a, b, c, d) + 1; l <= top; l++) fn(l, k);
      }
    }
  };
  each((l) => { start[l + 1]++; });
  for (let l = 1; l < nL + 2; l++) start[l] += start[l - 1];
  const cells = new Int32Array(start[nL + 1]), fill = start.slice();
  each((l, k) => { cells[fill[l]++] = k; });

  // Úsečky v buňkách se spojují přes společné hrany mřížky:
  // 2k = hrana z bodu k na východ, 2k + 1 = na sever
  const A = new Int32Array(2 * nx * ny).fill(-1), B = new Int32Array(2 * nx * ny).fill(-1);
  const link = (e, f) => {
    if (A[e] < 0) A[e] = f; else B[e] = f;
    if (A[f] < 0) A[f] = e; else B[f] = e;
  };
  let buf = new Float32Array(4096), edges = new Int32Array(4096);
  for (let l = 1; l < nL; l++) {
    const level = (l + L0) * gap;
    let ne = 0;
    if (edges.length < 4 * (start[l + 1] - start[l])) edges = new Int32Array(4 * (start[l + 1] - start[l]));
    for (let c = start[l]; c < start[l + 1]; c++) {
      const k = cells[c];
      const a = band[k] >= l, b = band[k + ny] >= l, d = band[k + ny + 1] >= l, e = band[k + 1] >= l;
      const S = 2 * k, E = 2 * (k + ny) + 1, N = 2 * (k + 1), W = 2 * k + 1;
      const from = ne;
      if (a !== b) edges[ne++] = S;
      if (b !== d) edges[ne++] = E;
      if (e !== d) edges[ne++] = N;
      if (a !== e) edges[ne++] = W;
      if (ne - from === 2) link(edges[from], edges[from + 1]);
      else if (a) { link(W, S); link(E, N); } else { link(S, E); link(N, W); }   // sedlo
    }
    const follow = (first) => {
      let n = 0, prev = -1, e = first, closed = false;
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (;;) {
        const k = e >> 1, j = k % ny, i = (k - j) / ny, east = !(e & 1);
        const u = z[k], v = z[east ? k + ny : k + 1], t = Math.min(1, Math.max(0, (level - u) / (v - u)));
        const x = (east ? i + t : i) * step, y = (east ? j : j + t) * step;
        if (n + 4 > buf.length) { const g = new Float32Array(buf.length * 2); g.set(buf); buf = g; }
        buf[n++] = x; buf[n++] = y;
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
        const p = A[e], q = B[e];
        A[e] = -2; B[e] = -2;                       // hotovo
        const next = p >= 0 && p !== prev && A[p] !== -2 ? p
          : q >= 0 && q !== prev && A[q] !== -2 ? q : -1;
        if (next < 0) { closed = n > 4 && (p === first || q === first); break; }
        prev = e; e = next;
      }
      if (closed) { buf[n++] = buf[0]; buf[n++] = buf[1]; }
      if (n >= 6) emit(l + L0, buf.slice(0, n), closed, [x0, x1, y0, y1]);
    };
    for (let c = 0; c < ne; c++) if (A[edges[c]] >= 0 && B[edges[c]] === -1) follow(edges[c]);
    for (let c = 0; c < ne; c++) if (A[edges[c]] >= 0) follow(edges[c]);
    for (let c = 0; c < ne; c++) { A[edges[c]] = -1; B[edges[c]] = -1; }
  }
}

/**
 * Pomocné vrstevnice jen tam, kde říkají něco navíc (_form_line_shift a
 * _select_form_lines na serveru). Server počítá posun a rozestup pro celou
 * mřížku, tady jen v bodech, kterých se čáry opravdu týkají.
 */
function formLineSelector(z, valid, nx, ny, step, interval, terrain) {
  const px = step / terrain, reach = Math.ceil(REACH_M / px);
  const around = [];
  for (let di = -reach; di <= reach; di++) {
    for (let dj = -reach; dj <= reach; dj++) {
      const d = Math.hypot(di, dj) * px;
      if ((di || dj) && d < REACH_M) around.push([d, di, dj]);
    }
  }
  around.sort((a, b) => a[0] - b[0]);
  const n = around.length;
  const D = Float32Array.from(around, (o) => o[0]);
  const DI = Int32Array.from(around, (o) => o[1]), DJ = Int32Array.from(around, (o) => o[2]);
  const DK = Int32Array.from(around, (o) => o[1] * ny + o[2]);
  const NONE = -(2 ** 31);
  const band = new Int32Array(z.length);
  for (let k = 0; k < z.length; k++) band[k] = valid && !valid[k] ? NONE : Math.floor(z[k] / interval);
  const shift = new Float32Array(z.length).fill(NaN), gap = new Float32Array(z.length);

  const compute = (k) => {
    const own = band[k];
    if (own === NONE) { shift[k] = 0; return; }
    const j = k % ny, i = (k - j) / ny;
    const free = i >= reach && j >= reach && i < nx - reach && j < ny - reach;
    let lo = REACH_M, hi = REACH_M, edge = Infinity, missing = 3;
    for (let o = 0; o < n && missing; o++) {
      let b = NONE;
      if (free) b = band[k + DK[o]];
      else {
        const a = i + DI[o], c = j + DJ[o];
        if (a >= 0 && c >= 0 && a < nx && c < ny) b = band[k + DK[o]];
      }
      if (b === own) continue;
      if (b === NONE) { if (edge === Infinity) edge = D[o]; }
      else if (b < own) { if (missing & 1) { lo = D[o]; missing &= 2; } }
      else if (missing & 2) { hi = D[o]; missing &= 1; }
    }
    const total = lo + hi;
    gap[k] = total;
    shift[k] = Math.max(lo, hi) > edge ? 0
      : Math.abs(z[k] / interval - own - lo / total) * Math.min(total, REACH_M);
  };

  let S = new Float32Array(1024), G = new Float32Array(1024), along = new Float64Array(1024);
  /** keep(čára, uzavřená, bbox, out(čára, od, do, uzavřená)) */
  return (line, closed, [x0, x1, y0, y1], out) => {
    const m = line.length / 2;
    if (m > S.length) { S = new Float32Array(2 * m); G = new Float32Array(2 * m); along = new Float64Array(2 * m); }
    const sample = (p, xy) => {
      const fi = Math.min(nx - 1.001, Math.max(0, xy[2 * p] / step));
      const fj = Math.min(ny - 1.001, Math.max(0, xy[2 * p + 1] / step));
      const i = Math.floor(fi), j = Math.floor(fj), a = fi - i, b = fj - j, k = i * ny + j;
      let s = 0, g = 0;
      for (let c = 0; c < 4; c++) {
        const q = k + (c & 1 ? ny : 0) + (c & 2 ? 1 : 0);
        const w = (c & 1 ? a : 1 - a) * (c & 2 ? b : 1 - b);
        if (w === 0) continue;
        if (Number.isNaN(shift[q])) compute(q);
        s += w * shift[q]; g += w * gap[q];
      }
      S[p] = s; G[p] = g;
    };
    let xy = line;
    for (let p = 0; p < m; p++) sample(p, xy);
    const ok = (p) => S[p] >= SHIFT_KEEP_M && G[p] >= MIN_GAP_M;
    if (closed) {
      const size = Math.max(x1 - x0, y1 - y0) / terrain;
      if (size < RING_M && length(xy, 0, m) / terrain < 2 * RING_M) {
        const g = G.slice(0, m).sort();
        const mid = m % 2 ? g[(m - 1) / 2] : (g[m / 2 - 1] + g[m / 2]) / 2;
        if (mid >= MIN_GAP_M) out(xy, 0, m, true);
        return;
      }
      let bad = 0;
      while (bad < m && ok(bad)) bad++;
      if (bad < m && bad > 0) {        // začátek kruhu mimo vybraný úsek
        const r = new Float32Array(line.length);
        r.set(line.subarray(2 * bad, 2 * (m - 1)));
        r.set(line.subarray(0, 2 * (bad + 1)), 2 * (m - 1 - bad));
        xy = r;
        for (let p = 0; p < m; p++) sample(p, xy);
      }
    }
    along[0] = 0;
    for (let p = 1; p < m; p++) {
      along[p] = along[p - 1] + Math.hypot(xy[2 * p] - xy[2 * p - 2], xy[2 * p + 1] - xy[2 * p - 1]) / terrain;
    }
    let a = -1, b = -1;
    const flush = () => {
      if (b <= a) return;
      let top = 0;
      for (let p = a; p <= b; p++) if (S[p] > top) top = S[p];
      if (top >= SHIFT_M) out(xy, a, b + 1, closed && a === 0 && b === m - 1);
    };
    for (let p = 0; p < m; p++) {
      if (!ok(p)) continue;
      if (a >= 0 && along[p] - along[b] > JOIN_M) { flush(); a = p; }
      if (a < 0) a = p;
      b = p;
    }
    if (a >= 0) flush();
  };
}

function length(xy, a, b) {
  let s = 0;
  for (let p = a + 1; p < b; p++) s += Math.hypot(xy[2 * p] - xy[2 * p - 2], xy[2 * p + 1] - xy[2 * p - 1]);
  return s;
}

function signedArea(xy) {
  let s = 0;
  for (let p = 0; p + 3 < xy.length; p += 2) s += xy[p] * xy[p + 3] - xy[p + 2] * xy[p + 1];
  return s / 2;
}

function containsPoint(xy, x, y) {
  let c = false;
  for (let p = 0; p + 3 < xy.length; p += 2) {
    const ya = xy[p + 1], yb = xy[p + 3];
    if ((ya > y) !== (yb > y) && x < (xy[p + 2] - xy[p]) * (y - ya) / (yb - ya) + xy[p]) c = !c;
  }
  return c;
}

/** Spádovky na nejvnitřnějších uzavřených vrstevnicích jam (find_slope_lines). */
function slopeTicks(rings, z, valid, nx, ny, step, head, minDiameter, out) {
  const minDiam = Math.max(minDiameter, SLOPE_MIN_DIAMETER_MM / 1000 * head.scale);
  const big = rings.filter((r) => 2 * Math.sqrt(Math.abs(r.area = signedArea(r.line)) / Math.PI) >= minDiam);
  if (!big.length) return;
  // Součty podél sloupců: průměrná výška uvnitř kruhu pak stojí jen jeho obvod
  const sum = new Float64Array(nx * (ny + 1)), cnt = new Int32Array(nx * (ny + 1));
  for (let i = 0; i < nx; i++) {
    for (let j = 0, k = i * ny, s = i * (ny + 1); j < ny; j++, k++, s++) {
      const v = !valid || valid[k] ? 1 : 0;
      sum[s + 1] = sum[s] + (v ? z[k] : 0);
      cnt[s + 1] = cnt[s] + v;
    }
  }
  const pits = big.filter(({ line, level }) => {
    let s = 0, c = 0;
    for (let p = 0; p + 3 < line.length; p += 2) {
      const xa = line[p] / step, xb = line[p + 2] / step;
      if (xa === xb) continue;
      const sign = xb > xa ? 1 : -1, from = Math.ceil(Math.min(xa, xb)), to = Math.max(xa, xb);
      for (let i = from; i < to; i++) {
        const y = (line[p + 1] + (line[p + 3] - line[p + 1]) * (i - xa) / (xb - xa)) / step;
        const at = i * (ny + 1) + Math.min(ny, Math.ceil(y));
        s += sign * sum[at]; c += sign * cnt[at];
      }
    }
    return Math.abs(c) * step * step >= 1 && c !== 0 && s / c < level;
  });
  for (const pit of pits) {
    const [x0, x1, y0, y1] = pit.box;
    const outer = pits.some((q) => q !== pit && Math.abs(q.area) < Math.abs(pit.area)
      && q.box[0] >= x0 && q.box[1] <= x1 && q.box[2] >= y0 && q.box[3] <= y1
      && containsPoint(pit.line, q.line[0], q.line[1]));
    if (outer) continue;
    const xy = pit.line, m = xy.length / 2, L = length(xy, 0, m), mm = L / head.scale * 1000;
    const n = mm < 12 ? 1 : mm < 30 ? 2 : 3, tick = head.tick_m[pit.key];
    for (let t = 0, p = 0, walked = 0; t < n; t++) {
      const target = (t + 0.5) / n * L;
      let d = 0;
      for (; p < m - 1; p++) {
        d = Math.hypot(xy[2 * p + 2] - xy[2 * p], xy[2 * p + 3] - xy[2 * p + 1]);
        if (d > 0 && walked + d >= target) break;
        walked += d;
      }
      if (p >= m - 1) break;
      const f = (target - walked) / d, dir = Math.sign(pit.area);
      const tx = (xy[2 * p + 2] - xy[2 * p]) / d, ty = (xy[2 * p + 3] - xy[2 * p + 1]) / d;
      const x = xy[2 * p] + f * d * tx, y = xy[2 * p + 1] + f * d * ty;
      out[pit.key].add(Float32Array.of(x, y, x - dir * ty * tick, y + dir * tx * tick));
    }
  }
}

/**
 * z: vyhlazený terén. Vrací { base, major, minor, ticks, minorTicks }, každé
 * jako { pts, ends } v metrech od levého dolního rohu oblasti.
 */
export function contourLayers(z, valid, head, interval, depMaxDiameter) {
  const { nx, ny, step } = head.terrain;
  const mm = head.norm_scale / 1000, terrain = head.norm_scale / 15000;
  const out = { base: new LineBuffer(), major: new LineBuffer(), minor: new LineBuffer() };
  const ticks = { base: new LineBuffer(), minor: new LineBuffer() };
  ticks.major = ticks.base;
  const rings = [];
  const keepForm = formLineSelector(z, valid, nx, ny, step, interval, terrain);
  const atEdge = (x0, x1, y0, y1) => x0 < 2 || y0 < 2 || x1 > head.width - 2 || y1 > head.height - 2;

  traceLevels(z, valid, nx, ny, step, interval / 2, (l, line, closed, box) => {
    const size = Math.max(box[1] - box[0], box[3] - box[2]);
    if (l % 2 === 0) {
      const key = l % 10 === 0 ? 'major' : 'base';
      if (closed && size < MIN_CLOSED_MM[key] * mm) return;
      out[key].add(line);
      if (closed) rings.push({ line, key, box, level: l * interval / 2 });
      return;
    }
    keepForm(line, closed, box, (xy, a, b, ring) => {
      if (ring) {
        if (size < MIN_CLOSED_MM.minor * mm) return;
        rings.push({ line: xy, key: 'minor', box, level: l * interval / 2 });
      } else if (length(xy, a, b) < MIN_OPEN_FORM_LINE_MM * mm) {
        let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
        for (let p = a; p < b; p++) {
          x0 = Math.min(x0, xy[2 * p]); x1 = Math.max(x1, xy[2 * p]);
          y0 = Math.min(y0, xy[2 * p + 1]); y1 = Math.max(y1, xy[2 * p + 1]);
        }
        if (!atEdge(x0, x1, y0, y1)) return;
      }
      out.minor.add(xy, 2 * a, 2 * b);
    });
  });
  slopeTicks(rings, z, valid, nx, ny, step, head, depMaxDiameter, ticks);
  return {
    base: out.base.done(), major: out.major.done(), minor: out.minor.done(),
    ticks: ticks.base.done(), minorTicks: ticks.minor.done(),
  };
}

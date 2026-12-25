/**
 * Podklady pro ladění mapy ze serveru (backend/app/core/tuning.py) a společné
 * pomůcky pro mřížky. Index v mřížce: i * ny + j, i roste na východ, j na sever.
 */

/** Rozdělí balíček na hlavičku a datovou část (Uint8Array). */
export function splitPackage(buffer) {
  const n = new DataView(buffer).getUint32(0, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, n)));
  return { head, body: new Uint8Array(buffer, 4 + n) };
}

const TYPES = { '|u1': Uint8Array, '<u2': Uint16Array, '<i4': Int32Array, '<f4': Float32Array };

export async function readBlob(body, blob) {
  const stream = new Blob([body.subarray(blob.at, blob.at + blob.size)]).stream()
    .pipeThrough(new DecompressionStream('deflate'));
  const raw = new Uint8Array(await new Response(stream).arrayBuffer());
  const Type = TYPES[blob.type];
  const b = Type.BYTES_PER_ELEMENT;
  if (b === 1) return raw;
  // bajtové roviny → prvky
  const n = raw.length / b, out = new Uint8Array(raw.length);
  for (let p = 0; p < b; p++) for (let k = 0, s = p * n; k < n; k++) out[k * b + p] = raw[s + k];
  return new Type(out.buffer);
}

/** Výšky terénu (m) a maska platných bodů (null = platí všechny). */
export async function readTerrain(body, t) {
  const r = await readBlob(body, t.data);
  const z = new Float32Array(r.length);
  for (let i = 0, k = 0; i < t.nx; i++) {
    for (let j = 0; j < t.ny; j++, k++) {
      if (j) r[k] += r[k - 1];
      if (i) r[k] += r[k - t.ny];
      if (i && j) r[k] -= r[k - t.ny - 1];
      z[k] = r[k] * t.q + t.base;
    }
  }
  return { z, valid: t.valid ? await readBlob(body, t.valid) : null };
}

/** Sbírá čáry do dvou polí, která jdou mezi vlákny předat bez kopírování. */
export class LineBuffer {
  constructor() { this.pts = new Float32Array(1 << 14); this.n = 0; this.ends = []; }

  add(line, from = 0, to = line.length) {
    const need = this.n + to - from;
    if (need > this.pts.length) {
      const bigger = new Float32Array(Math.max(need, this.pts.length * 2));
      bigger.set(this.pts.subarray(0, this.n));
      this.pts = bigger;
    }
    this.pts.set(from === 0 && to === line.length ? line : line.subarray(from, to), this.n);
    this.n = need;
    this.ends.push(need);
  }

  done() { return { pts: this.pts.slice(0, this.n), ends: Uint32Array.from(this.ends) }; }
}

/** Zaokrouhlení jako v Pythonu (poloviny k sudému číslu). */
export function pyRound(v) {
  const f = Math.floor(v), d = v - f;
  return d < 0.5 || (d === 0.5 && f % 2 === 0) ? f : f + 1;
}

/**
 * Obrys oblastí s hodnotou `value` v mřížce tříd `g`, oblast vždy vlevo, buňky
 * spojené jen hranou. `cells` = indexy buněk, kterých se to může týkat (null =
 * všechny). Vrací čáry v metrech, zbavené schodů.
 *
 * Vyhlazení i ředění závisí jen na poloze bodů, takže hranice dvou sousedních
 * tříd vyjde z obou stran stejně a nevznikají mezi nimi mezery.
 */
export function outlines(g, nx, ny, step, value, cells, visited, out) {
  let xs = new Float64Array(4096), ys = new Float64Array(4096);
  const inside = (i, j) => i >= 0 && j >= 0 && i < nx && j < ny && g[i * ny + j] === value;
  const total = cells ? cells.length : nx * ny;
  for (let c = 0; c < total; c++) {
    const k = cells ? cells[c] : c;
    if (g[k] !== value || visited[k]) continue;
    const j0 = k % ny, i0 = (k - j0) / ny;
    if (j0 > 0 && g[k - 1] === value) continue;       // spodní hrana není na okraji
    // začátek: spodní hrana buňky, směr na východ (dx, dy); buňka je vlevo
    let i = i0, j = j0, dx = 1, dy = 0, n = 0;
    do {
      if (n === xs.length) {
        const a = new Float64Array(n * 2), b = new Float64Array(n * 2);
        a.set(xs); b.set(ys); xs = a; ys = b;
      }
      xs[n] = i + dx / 2; ys[n++] = j + dy / 2;       // střed hrany
      if (dx === 1) visited[i * ny + j] = 1;
      i += dx; j += dy;
      // buňky před vrcholem vlevo a vpravo od směru pohybu
      const li = i + (dx - dy - 1) / 2, lj = j + (dy + dx - 1) / 2;
      const ri = i + (dx + dy - 1) / 2, rj = j + (dy - dx - 1) / 2;
      if (!inside(li, lj)) { const t = dx; dx = -dy; dy = t; }            // vlevo
      else if (inside(ri, rj)) { const t = dx; dx = dy; dy = -t; }        // vpravo
    } while (i !== i0 || j !== j0 || dx !== 1);
    const line = new Float32Array(2 * n + 2);
    let m = 0;
    for (let p = 0; p < n; p++) {
      if (n > 12 && (Math.floor(xs[p]) + Math.floor(ys[p])) % 2) continue;
      let x = 0, y = 0;                                // váhy 1 4 6 4 1
      for (let d = -2; d <= 2; d++) {
        const q = (p + d + 2 * n) % n, w = d === 0 ? 6 : d === 1 || d === -1 ? 4 : 1;
        x += w * xs[q]; y += w * ys[q];
      }
      line[m++] = x / 16 * step; line[m++] = y / 16 * step;
    }
    if (m < 6) continue;
    line[m++] = line[0]; line[m++] = line[1];
    out.add(line, 0, m);
  }
}

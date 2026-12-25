import React, { useCallback, useEffect, useMemo, useRef } from 'react';
import { symbolColor, MAP_PAPER } from './VectorPreview';
import { mapOrder, WATER } from '../mapOrder';
import { ZoomButtons } from './MapCanvas';

/**
 * Náhled mapy na <canvas>: zvládne i desítky tisíc čar, takže se dá překreslovat
 * za tažení posuvníku. Souřadnice jsou metry od levého dolního rohu dat.
 *
 * tuned: { vrstva: výsledek } z useTuning — nahradí stejnou vrstvu ze serveru.
 */
const LAYER_OF_CODE = {
  101: 'contours', 102: 'contours', 103: 'contours',
  201: 'rocks', 202: 'rocks', 206: 'rocks',
  109: 'forms', 111: 'forms', 112: 'forms',
  401: 'vegetation', 403: 'vegetation', 405: 'vegetation', 406: 'vegetation', 408: 'vegetation', 410: 'vegetation',
};
// Tloušťka na mapě v mm (1:15 000, sprint 1:4 000) a nejmenší v pixelech
const LINE = {
  101: { mm: 0.14, sprint: 0.21, px: 0.8 },
  102: { mm: 0.25, sprint: 0.3, px: 1.4 },
  103: { mm: 0.1, sprint: 0.15, px: 0.7, dash: [2, 0.2], sprintDash: [3, 0.3] },
  201: { mm: 0.35, sprint: 0.5, px: 1.6 },
  202: { mm: 0.25, sprint: 0.3, px: 1.1 },
};
// Čárky srázů po svahu, vpravo od čáry: rozteč a délka v mm
const TICK = { mm: 0.12, sprint: 0.18, gap: 0.5, sprintGap: 0.75, len: 0.575, sprintLen: 0.75 };
const MAX_ZOOM = 60, MIN_ZOOM = 0.5;
const SLOW_MS = 24;      // pomalejší překreslení při posunu nahradí posunutý obrázek

function addLines(path, { pts, ends }) {
  for (let e = 0, a = 0; e < ends.length; a = ends[e++]) {
    path.moveTo(pts[a], pts[a + 1]);
    for (let i = a + 2; i < ends[e]; i += 2) path.lineTo(pts[i], pts[i + 1]);
  }
  return path;
}

/** Čárky podél čar { pts, ends } (metry); m = metrů na mm mapy. */
function addTicks(path, { pts, ends }, m, sprint) {
  const gap = (sprint ? TICK.sprintGap : TICK.gap) * m, len = (sprint ? TICK.sprintLen : TICK.len) * m;
  for (let e = 0, a = 0; e < ends.length; a = ends[e++]) {
    let left = gap / 2;
    for (let i = a + 2; i < ends[e]; i += 2) {
      const x = pts[i - 2], y = pts[i - 1], dx = pts[i] - x, dy = pts[i + 1] - y, d = Math.hypot(dx, dy);
      for (; d > 0 && left <= d; left += gap) {
        const px = x + dx * left / d, py = y + dy * left / d;
        path.moveTo(px, py);
        path.lineTo(px + dy / d * len, py - dx / d * len);
      }
      left -= d;
    }
  }
  return path;
}

const item = (code, group, kind) => ({ code: String(code), group, kind, path: null, points: null });

function serverItems(vectorData) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  const extend = (c) => {
    if (typeof c[0] === 'number') {
      if (c[0] < x0) x0 = c[0]; if (c[0] > x1) x1 = c[0];
      if (c[1] < y0) y0 = c[1]; if (c[1] > y1) y1 = c[1];
    } else c.forEach(extend);
  };
  vectorData.features.forEach((f) => f.geometry && extend(f.geometry.coordinates));
  if (x0 === Infinity) return null;

  const byKey = new Map();
  const get = (p, kind) => {
    const key = `${p.code}|${p.group}|${!!p.lidar}|${kind}`;
    if (!byKey.has(key)) {
      byKey.set(key, { ...item(p.code, p.group, kind), layer: p.lidar ? LAYER_OF_CODE[p.code] : undefined });
    }
    return byKey.get(key);
  };
  const ring = (path, c) => c.forEach(([x, y], i) => (i ? path.lineTo(x - x0, y - y0) : path.moveTo(x - x0, y - y0)));
  vectorData.features.forEach(({ geometry: g, properties: p }) => {
    if (!g || !p?.code) return;
    const many = g.type.startsWith('Multi') ? g.coordinates : [g.coordinates];
    if (g.type.endsWith('Point')) {
      const it = get(p, 'point');
      it.points = it.points || [];
      many.forEach(([x, y]) => it.points.push(x - x0, y - y0));
    } else if (g.type.endsWith('LineString')) {
      const it = get(p, 'line');
      it.path = it.path || new Path2D();
      many.forEach((c) => {
        ring(it.path, c);
        // srázy i s body čar, ať se dají dokreslit čárky po svahu
        if (p.lidar && LAYER_OF_CODE[p.code] === 'rocks') {
          it.lines = it.lines || { pts: [], ends: [] };
          c.forEach(([x, y]) => it.lines.pts.push(x - x0, y - y0));
          it.lines.ends.push(it.lines.pts.length);
        }
      });
    } else if (g.type.endsWith('Polygon')) {
      // každý mnohoúhelník zvlášť, ať se překryvy navzájem nevyruší
      const it = get(p, 'area');
      it.paths = it.paths || [];
      many.forEach((poly) => {
        const path = new Path2D();
        poly.forEach((c) => { ring(path, c); path.closePath(); });
        it.paths.push(path);
      });
    }
  });
  return { x0, y0, width: Math.max(x1 - x0, 1), height: Math.max(y1 - y0, 1), items: [...byKey.values()] };
}

function tunedItems(layer, result) {
  const out = [];
  if (layer === 'contours') {
    for (const [code, keys] of [[101, ['base', 'ticks']], [102, ['major']], [103, ['minor']]]) {
      const path = new Path2D();
      keys.forEach((k) => addLines(path, result[k]));
      out.push({ ...item(code, 'contours', 'line'), path });
    }
    // spádovky pomocných vrstevnic plnou čarou, přerušovaná by z nich nic nenechala
    out.push({ ...item(103, 'contours', 'line'), path: addLines(new Path2D(), result.minorTicks), solid: true });
  } else if (layer === 'forms') {
    Object.entries(result).forEach(([code, points]) => out.push({ ...item(code, 'contours', 'point'), points }));
  } else {
    Object.entries(result).forEach(([code, lines]) => out.push(code === '201' || code === '202'
      ? { ...item(code, layer, 'line'), path: addLines(new Path2D(), lines), lines }
      : { ...item(code, layer, 'area'), paths: [addLines(new Path2D(), lines)] }));
  }
  return out;
}

/** Kódy, které v naladěných vrstvách opravdu něco kreslí: [{ code, group }]. */
export function tunedCodes(tuned) {
  const out = [];
  const add = (code, group, lines) => { if (lines.ends ? lines.ends.length : lines.length) out.push({ code: String(code), group }); };
  Object.entries(tuned || {}).forEach(([layer, result]) => {
    if (layer === 'contours') {
      add(101, 'contours', result.base); add(102, 'contours', result.major); add(103, 'contours', result.minor);
    } else Object.entries(result).forEach(([code, r]) => add(code, layer === 'forms' ? 'contours' : layer, r));
  });
  return out;
}

// lidarový porost dospod, ostatní podle barev klíče
const rank = (it, sprint) => (it.kind === 'area' && it.layer === 'vegetation' ? -1 : mapOrder(it.code, it.kind, sprint));

function drawPoints(ctx, it, s, m) {
  const r = Math.max(0.25 * m, 1.5 / s);       // kupka má na mapě 0,5 mm
  ctx.beginPath();
  for (let i = 0; i < it.points.length; i += 2) {
    const x = it.points[i], y = it.points[i + 1];
    if (it.code === '111') { ctx.moveTo(x - 1.4 * r, y + 0.6 * r); ctx.arc(x, y + 0.6 * r, 1.4 * r, Math.PI, 2 * Math.PI); }
    else if (it.code === '112') { ctx.moveTo(x - 1.3 * r, y + 1.4 * r); ctx.lineTo(x, y - 1.4 * r); ctx.lineTo(x + 1.3 * r, y + 1.4 * r); }
    else { ctx.moveTo(x + r, y); ctx.arc(x, y, r, 0, 2 * Math.PI); }
  }
  if (it.code === '111' || it.code === '112') { ctx.lineWidth = 0.7 * r; ctx.stroke(); } else ctx.fill();
}

export default function VectorMap({ vectorData, tuned, tuneHead, selectedCodes, symbolColors, scale }) {
  const canvasRef = useRef(null);
  const wrapRef = useRef(null);
  const view = useRef(null);                   // { s: px na metr, x, y: levý dolní roh dat v px }
  const shot = useRef(null);                   // poslední úplné vykreslení { canvas, view, ms }
  const frame = useRef(0);
  const settle = useRef(0);
  const pointers = useRef(new Map());

  const base = useMemo(() => (vectorData?.features?.length ? serverItems(vectorData) : null), [vectorData]);

  // Cesty se staví jen pro vrstvu, která se právě změnila
  const cache = useRef({});
  const items = useMemo(() => {
    if (!base) return [];
    const all = base.items.filter((it) => !(it.layer && tuned?.[it.layer]));
    Object.entries(tuned || {}).forEach(([layer, result]) => {
      if (cache.current[layer]?.result !== result) {
        cache.current[layer] = { result, items: tunedItems(layer, result).map((it) => ({ ...it, layer, tuned: true })) };
      }
      all.push(...cache.current[layer].items);
    });
    const sprint = scale && scale <= 5000;
    return all.map((it, i) => [it, i, rank(it, sprint)]).sort((a, b) => a[2] - b[2] || a[1] - b[1]).map(([it]) => it);
  }, [base, tuned, scale]);

  const paint = useCallback((ctx, v, ratio) => {
    const sprint = scale && scale <= 5000, m = sprint ? scale / 1000 : 15;    // metrů na mm mapy
    const s = v.s;
    const place = (dx, dy) => ctx.setTransform(ratio * s, 0, 0, -ratio * s, ratio * (v.x + dx * s), ratio * (v.y - dy * s));
    for (const it of items) {
      if (selectedCodes && !selectedCodes.has(it.code)) continue;
      const color = symbolColor(it.code === '111' ? '112' : it.code, it.group, symbolColors);
      ctx.save();
      if (it.tuned && tuneHead) {
        place(tuneHead.x0 - base.x0, tuneHead.y0 - base.y0);
        ctx.beginPath(); ctx.rect(0, 0, tuneHead.width, tuneHead.height); ctx.clip();
      } else place(0, 0);
      ctx.fillStyle = color; ctx.strokeStyle = color; ctx.lineJoin = 'round';
      if (it.kind === 'area') {
        const solid = mapOrder(it.code, it.kind, sprint) >= WATER;
        ctx.globalAlpha = solid ? 1 : 0.45;
        it.paths.forEach((p) => ctx.fill(p, 'evenodd'));
        ctx.globalAlpha = solid ? 1 : 0.7;
        ctx.lineWidth = 0.5 / s;
        it.paths.forEach((p) => ctx.stroke(p));
      } else if (it.kind === 'line') {
        const l = (it.group === 'contours' || it.lines) && LINE[it.code];
        ctx.lineWidth = l ? Math.max((sprint ? l.sprint : l.mm) * m, l.px / s) : 1.1 / s;
        if (l?.dash && !it.solid) ctx.setLineDash((sprint ? l.sprintDash : l.dash).map((d) => d * m));
        ctx.stroke(it.path);
        if (it.lines && m * s * TICK.len > 2) {      // zdálky by čárky jen splývaly
          if (it.ticksFor !== m) { it.ticks = addTicks(new Path2D(), it.lines, m, sprint); it.ticksFor = m; }
          ctx.lineWidth = Math.max((sprint ? TICK.sprint : TICK.mm) * m, 0.6 / s);
          ctx.stroke(it.ticks);
        }
      } else drawPoints(ctx, it, s, m);
      ctx.restore();
    }
  }, [items, base, tuneHead, selectedCodes, symbolColors, scale]);

  const draw = useCallback((moving) => {
    const canvas = canvasRef.current;
    if (!canvas || !base) return;
    const ratio = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    const W = Math.round(w * ratio), H = Math.round(h * ratio);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    if (!view.current || view.current.fitted) {
      const s = Math.min(w / base.width, h / base.height) * 0.96;
      view.current = { s, x: (w - base.width * s) / 2, y: (h + base.height * s) / 2, fitted: true, fit: s };
    }
    const v = view.current, ctx = canvas.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = MAP_PAPER;
    ctx.fillRect(0, 0, W, H);
    clearTimeout(settle.current);
    const old = shot.current;
    if (moving && old && old.ms > SLOW_MS) {
      const f = v.s / old.view.s;
      ctx.drawImage(old.canvas, ratio * (v.x - old.view.x * f), ratio * (v.y - old.view.y * f),
        old.canvas.width * f, old.canvas.height * f);
      settle.current = setTimeout(() => draw(false), 120);
      return;
    }
    const t0 = performance.now();
    paint(ctx, v, ratio);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    // čtení jednoho bodu počká na dokreslení, jinak by se změřilo jen zadání
    ctx.getImageData(0, 0, 1, 1);
    const ms = performance.now() - t0;
    if (ms > SLOW_MS) {
      const copy = old?.canvas || document.createElement('canvas');
      copy.width = W; copy.height = H;
      copy.getContext('2d').drawImage(canvas, 0, 0);
      shot.current = { canvas: copy, view: { ...v }, ms };
    } else shot.current = null;
  }, [base, paint]);

  const request = useCallback((moving) => {
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => draw(moving));
  }, [draw]);

  useEffect(() => { request(false); }, [request]);
  useEffect(() => {
    const o = new ResizeObserver(() => request(false));
    o.observe(wrapRef.current);
    return () => { o.disconnect(); cancelAnimationFrame(frame.current); clearTimeout(settle.current); };
  }, [request]);

  const zoomAt = useCallback((x, y, factor) => {
    const v = view.current;
    if (!v) return;
    const s = Math.min(Math.max(v.s * factor, v.fit * MIN_ZOOM), v.fit * MAX_ZOOM), f = s / v.s;
    view.current = { s, x: x - (x - v.x) * f, y: y - (y - v.y) * f, fit: v.fit };
    request(true);
  }, [request]);
  const zoomCenter = (f) => zoomAt(canvasRef.current.clientWidth / 2, canvasRef.current.clientHeight / 2, f);
  const at = (e) => {
    const r = canvasRef.current.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  // Kolečko musí být non-passive, jinak nejde preventDefault (scroll stránky)
  useEffect(() => {
    const canvas = canvasRef.current;
    const onWheel = (e) => {
      e.preventDefault();
      const p = at(e);
      zoomAt(p.x, p.y, Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0018)));
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, [zoomAt]);

  const onPointerMove = (e) => {
    const pts = pointers.current, prev = pts.get(e.pointerId), v = view.current;
    if (!prev || !v) return;
    const now = at(e);
    pts.set(e.pointerId, now);
    if (pts.size === 1) {
      view.current = { s: v.s, fit: v.fit, x: v.x + now.x - prev.x, y: v.y + now.y - prev.y };
      request(true);
    } else if (pts.size === 2) {
      const other = [...pts].find(([id]) => id !== e.pointerId)[1];
      const dist = (p) => Math.max(1, Math.hypot(p.x - other.x, p.y - other.y));
      zoomAt((now.x + other.x) / 2, (now.y + other.y) / 2, dist(now) / dist(prev));
    }
  };
  const onPointerUp = (e) => pointers.current.delete(e.pointerId);

  return (
    <div ref={wrapRef} style={{ position: 'relative', width: '100%', height: '100%', background: MAP_PAPER, overflow: 'hidden' }}>
      <canvas
        ref={canvasRef}
        style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', cursor: 'grab', touchAction: 'none' }}
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); pointers.current.set(e.pointerId, at(e)); }}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={(e) => { const p = at(e); zoomAt(p.x, p.y, 2); }}
      />
      <ZoomButtons onIn={() => zoomCenter(1.5)} onOut={() => zoomCenter(1 / 1.5)}
        onFit={() => { view.current = null; request(false); }} />
    </div>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getJobStatus, getTuneData, getVectorsUrl, retuneJob } from '../api';
import { readBlob, splitPackage } from './grid.js';
import { selectForms } from './forms.js';

/** Na kterých nastaveních která vrstva závisí (LAYER_PARAMS v backend/app/core/tuning.py). */
const LAYER_PARAMS = {
  contours: ['contour_interval', 'sigma', 'dep_max_diameter'],
  rocks: ['slope_threshold'],
  vegetation: ['bins'],
  forms: ['dep_min_diameter', 'dep_max_diameter', 'dep_min_depth',
    'kno_min_diameter', 'kno_max_diameter', 'kno_min_height'],
};
const LAYERS = Object.keys(LAYER_PARAMS);

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const differs = (layer, a, b) => LAYER_PARAMS[layer].some((k) => !same(a[k], b[k]));

const IDLE = {
  status: 'idle', head: null, params: null, applied: null, results: {}, busy: {}, error: null,
  rev: 0, vectors: null,
};

/**
 * Ladění parametrů hotové mapy. Vrstvy se počítají v prohlížeči (worker.js),
 * server se zapojí až po apply(), kdy přepočítá PNG a GPKG.
 *
 * results: { vrstva: výsledek } jen pro vrstvy, které uživatel změnil; ostatní
 * platí tak, jak přišly ze serveru.
 * rev, vectors: počet přepočtů na serveru a vektory z posledního z nich.
 */
export default function useTuning(jobId) {
  const [state, setState] = useState(IDLE);
  const [apply, setApply] = useState({ status: 'idle', progress: 0, error: null });
  const runners = useRef({});
  const live = useRef(null);         // jobId, ke kterému patří běžící výpočty
  const params = useRef(null);
  const applied = useRef(null);

  const stop = useCallback(() => {
    Object.values(runners.current).forEach((r) => r.worker && r.worker.terminate());
    runners.current = {};
  }, []);

  useEffect(() => {
    live.current = jobId;
    params.current = null;
    applied.current = null;
    setState(IDLE);
    setApply({ status: 'idle', progress: 0, error: null });
    return () => { live.current = null; stop(); };
  }, [jobId, stop]);

  const finish = useCallback((layer, result) => {
    setState((s) => ({ ...s, results: { ...s.results, [layer]: result }, busy: { ...s.busy, [layer]: false } }));
  }, []);

  const load = useCallback(async () => {
    const id = jobId;
    if (typeof DecompressionStream === 'undefined' || typeof Worker === 'undefined') {
      setState((s) => ({ ...s, status: 'unsupported' }));
      return;
    }
    setState((s) => ({ ...s, status: 'loading', error: null }));
    try {
      const { head, body } = splitPackage(await getTuneData(id));
      const cands = await readBlob(body, head.forms);
      if (live.current !== id) return;
      runners.current.forms = { compute: (p) => selectForms(cands, p) };
      for (const layer of ['contours', 'rocks', 'vegetation']) {
        if (layer !== 'contours' && !head[layer]) continue;     // v oblasti není co ladit
        const worker = new Worker(new URL('./worker.js', import.meta.url));
        const r = { worker, running: false, wanted: null };
        runners.current[layer] = r;
        worker.onmessage = ({ data }) => {
          r.running = false;
          if (data.error) {
            console.error(`Ladění (${layer}):`, data.error);
            setState((s) => ({ ...s, error: data.error, busy: { ...s.busy, [layer]: false } }));
          } else if (r.cancelled) r.cancelled = false;     // mezitím vráceno původní nastavení
          else if (!r.wanted) finish(layer, data.result);
          else setState((s) => ({ ...s, results: { ...s.results, [layer]: data.result } }));
          r.next();
        };
        worker.onerror = (e) => {
          r.running = false;
          setState((s) => ({ ...s, error: e.message || 'worker', busy: { ...s.busy, [layer]: false } }));
        };
        // Počítá se vždy jen poslední poloha posuvníku, mezilehlé se přeskočí
        r.next = () => {
          if (r.running || !r.wanted) return;
          r.running = true;
          r.worker.postMessage({ params: r.wanted });
          r.wanted = null;
        };
        worker.postMessage({ layer, head, body });
      }
      params.current = head.params;
      applied.current = head.params;
      setState({ ...IDLE, status: 'ready', head, params: head.params, applied: head.params });
    } catch (err) {
      if (live.current !== id) return;
      console.error('Podklady pro ladění', err);
      stop();
      setState((s) => ({ ...s, status: 'error' }));
    }
  }, [jobId, finish, stop]);

  const change = useCallback((patch) => {
    const before = params.current, after = { ...before, ...patch };
    params.current = after;
    const busy = {};
    let forms = null;
    LAYERS.forEach((layer) => {
      const r = runners.current[layer];
      if (!r || !differs(layer, before, after)) return;
      if (r.compute) { forms = r.compute(after); return; }
      r.wanted = after;
      r.cancelled = false;
      busy[layer] = true;
      r.next();
    });
    setState((s) => ({
      ...s, params: after, busy: { ...s.busy, ...busy },
      results: forms ? { ...s.results, forms } : s.results,
    }));
  }, []);

  // Vrstvy, které se shodují se serverem, zase převzít od něj
  const dropApplied = useCallback(() => {
    setState((s) => {
      const results = {}, busy = {};
      LAYERS.forEach((layer) => {
        if (!differs(layer, params.current, applied.current)) return;
        if (s.results[layer]) results[layer] = s.results[layer];
        busy[layer] = s.busy[layer];
      });
      return { ...s, params: params.current, applied: applied.current, results, busy };
    });
  }, []);

  const reset = useCallback(() => {
    Object.values(runners.current).forEach((r) => { r.wanted = null; r.cancelled = !!r.running; });
    params.current = applied.current;
    dropApplied();
  }, [dropApplied]);

  const submit = useCallback(async () => {
    const id = jobId, sent = params.current;
    setApply({ status: 'running', progress: 0, error: null });
    try {
      await retuneJob(id, sent);
      let misses = 0;
      for (;;) {
        await new Promise((r) => setTimeout(r, 1000));
        if (live.current !== id) return;
        let job;
        try { job = await getJobStatus(id); misses = 0; } catch (err) {
          if (err.response || ++misses > 10) throw err;    // krátký výpadek sítě nevadí
          continue;
        }
        const r = job.retune || {};
        if (r.status === 'error') throw new Error(r.error || r.step);
        if (r.status === 'done') break;
        setApply({ status: 'running', progress: r.progress || 0, error: null });
      }
      if (live.current !== id) return;
      const res = await fetch(`${getVectorsUrl(id)}?v=${Date.now()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const vectors = await res.json();
      if (live.current !== id) return;
      applied.current = sent;
      dropApplied();
      setState((s) => ({ ...s, vectors, rev: s.rev + 1 }));
      setApply({ status: 'done', progress: 100, error: null });
    } catch (err) {
      if (live.current !== id) return;
      const detail = err.response?.data?.detail;
      setApply({ status: 'error', progress: 0, error: typeof detail === 'string' ? detail : err.message });
    }
  }, [jobId, dropApplied]);

  const dirty = !!state.params && !same(state.params, state.applied);
  return useMemo(
    () => ({ ...state, dirty, apply, load, change, reset, submit }),
    [state, dirty, apply, load, change, reset, submit],
  );
}

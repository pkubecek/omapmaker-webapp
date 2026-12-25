/* eslint-disable no-restricted-globals */
/**
 * Výpočet jedné vrstvy mimo hlavní vlákno. První zpráva { layer, head, body }
 * připraví data, další { params } vrátí { result, ms }.
 */
import { readBlob, readTerrain } from './grid.js';
import { contourLayers, smooth } from './contours.js';
import { vegetationAreas } from './vegetation.js';
import { rockAreas, steepCells } from './rocks.js';

const LAYERS = {
  async contours(head, body) {
    const { z, valid } = await readTerrain(body, head.terrain);
    const t = head.terrain;
    let last = null, smoothed = null;
    return (p) => {
      if (p.sigma !== last) { smoothed = smooth(z, t.nx, t.ny, t.step, p.sigma); last = p.sigma; }
      return contourLayers(smoothed, valid, head, p.contour_interval, p.dep_max_diameter);
    };
  },
  async rocks(head, body) {
    const slope = await readBlob(body, head.slope.data);
    const steep = steepCells(slope);
    const work = { g: new Uint8Array(slope.length), visited: new Uint8Array(slope.length) };
    return (p) => ({ 201: rockAreas(slope, steep, head, p.slope_threshold, work) });
  },
  async vegetation(head, body) {
    const v = head.vegetation;
    const veg = await readBlob(body, v.data), forest = v.forest && await readBlob(body, v.forest);
    return (p) => vegetationAreas(veg, forest, head, p.bins);
  },
};

let run = null;
self.onmessage = async ({ data }) => {
  try {
    if (data.layer) run = LAYERS[data.layer](data.head, data.body);
    else {
      const compute = await run;
      const t0 = performance.now();
      const result = compute(data.params);
      const ms = performance.now() - t0;
      const buffers = Object.values(result).flatMap((l) => [l.pts.buffer, l.ends.buffer]);
      self.postMessage({ result, ms }, buffers);
    }
  } catch (err) {
    self.postMessage({ error: String((err && err.message) || err) });
  }
};

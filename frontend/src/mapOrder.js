/**
 * Pořadí znaků v náhledu podle barev klíče (zdola): plochy, zpevněné plochy,
 * hnědá, voda, modré linie, zelené body, černá. Stejné pořadí má PNG
 * (backend/app/core/symbols.py, draw_order).
 */
const BAND = {};
[
  '213 214 302 307 308 310 401 402 403 404 405 406 407 408 409 410 411 412 413 414 520',
  '501',
  '101 102 103 104 105 106 107 108 109 110 111 112 113 114 115',
  '301',
  '303 304 305 306 309 311 312 313',
  '417 418 419',
].forEach((codes, band) => codes.split(' ').forEach((c) => { BAND[c] = band; }));

export const WATER = 3;          // odtud nahoru plochy kryjí, co je pod nimi
const BLACK = 6;
const BUILDINGS = { 521: 0.5, 522: 0.6, 502: 0.2, 510: 0.9 };
const KIND = { area: 0.1, line: 0.3, point: 0.4 };

export function mapOrder(code, kind, sprint) {
  const c = String(code).slice(0, 3);
  const band = sprint && (c === '503' || c === '505') ? 1 : BAND[c] ?? BLACK;
  if (band === 1 && kind === 'line') return 1.3;
  return band + (band === BLACK && BUILDINGS[c] !== undefined ? BUILDINGS[c] : KIND[kind]);
}

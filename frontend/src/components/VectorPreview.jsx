// Zjednodušené barvy podle skupiny — jen pro orientaci v náhledu,
// přesnou ISOM kartografii dělá až serverový PNG export.
const GROUP_COLOR = {
  contours: '#c07a30',
  rocks: '#000000',
  water: '#2f7fd6',
  vegetation: '#2f8f4e',
  roads: '#8a1f1f',
  man_made: '#000000',
  buildings: '#000000',
  private: '#b08d57',
  other: '#888888',
};

export const MAP_PAPER = '#faf8f2';

export function symbolColor(code, group, symbolColors) {
  return (symbolColors && symbolColors[code]) || GROUP_COLOR[group] || '#555';
}

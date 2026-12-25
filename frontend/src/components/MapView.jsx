import React, { useEffect, useRef, useState, useCallback } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { startCuzkDownload, getCuzkStatus, cancelCuzkDownload, startPolandDownload, getPolandStatus, cancelPolandDownload,
  startItalyDownload, getItalyStatus, cancelItalyDownload,
  startAutoDownload, getAutoStatus, cancelAutoDownload } from '../api';
import COVERAGE from './coverage';
import { t as tr, tServer, useT, useLang } from '../i18n';

// Max. strana vybrané oblasti (km) — stejný limit hlídá backend (MAX_BBOX_SIDE_KM v routes/download.py)
const MAX_BBOX_SIDE_KM = 7;

// Tooltip styl pro country polygony
if (typeof document !== 'undefined') {
  const s = document.createElement('style');
  s.textContent = [
    '.map-country-tooltip{background:rgba(15,42,54,0.82);color:#fff;border:none;',
    'box-shadow:none;font-family:monospace;font-size:11px;padding:3px 8px;',
    'border-radius:4px;white-space:nowrap;}',
    '.map-country-tooltip::before{display:none;}',
    '.leaflet-interactive{outline:none;}',
    '.leaflet-interactive:focus{outline:none;}',
  ].join('');
  document.head.appendChild(s);
}

delete L.Icon.Default.prototype._getIconUrl;
L.Icon.Default.mergeOptions({
  iconRetinaUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png',
  iconUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png',
  shadowUrl: 'https://unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png',
});

const S = {
  wrap: { flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' },
  toolbar: {
    display: 'flex', alignItems: 'center', gap: 6,
    padding: '8px 12px', background: 'var(--panel-bg)',
    borderBottom: '0.5px solid var(--panel-border)', flexShrink: 0, flexWrap: 'wrap',
  },
  toolBtn: {
    display: 'flex', alignItems: 'center', gap: 4, background: 'none',
    border: '0.5px solid var(--panel-border)', borderRadius: 'var(--radius-sm)',
    padding: '4px 10px', fontSize: 11, cursor: 'pointer',
    color: 'var(--text-secondary)', fontFamily: 'var(--sans)', transition: 'background 0.15s',
  },
  toolBtnActive: { background: 'var(--accent-soft)', color: 'var(--accent-strong)', borderColor: 'var(--accent-soft-strong)' },
  divider: { width: '0.5px', height: 16, background: 'var(--panel-border)', margin: '0 2px', flexShrink: 0 },
  bboxInfo: { fontFamily: 'var(--mono)', fontSize: 10, color: 'var(--text-secondary)' },
  mapContainer: { flex: 1, position: 'relative' },
  toolCtrl: {
    position: 'absolute', top: 10, left: 10, zIndex: 1000,
    display: 'flex', background: 'var(--overlay-bg)',
    border: '0.5px solid var(--panel-border)', borderRadius: 'var(--radius-sm)',
    boxShadow: '0 2px 8px var(--shadow)', overflow: 'hidden',
  },
  toolCtrlBtn: {
    display: 'flex', alignItems: 'center', gap: 4, background: 'none',
    border: 'none', padding: '6px 10px', fontSize: 11, cursor: 'pointer',
    color: 'var(--text-secondary)', fontFamily: 'var(--sans)', transition: 'background 0.15s',
  },
  toolCtrlBtnActive: { background: 'var(--accent-soft)', color: 'var(--accent-strong)' },
  rightStack: {
    position: 'absolute', top: 10, right: 10, zIndex: 1000,
    display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 8,
  },
  helpBtn: {
    width: 40, height: 40, padding: 0, borderRadius: '50%',
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    background: 'var(--overlay-bg)', border: '0.5px solid var(--panel-border)',
    boxShadow: '0 2px 8px var(--shadow)', cursor: 'pointer',
    fontWeight: 600, fontSize: 17, color: 'var(--text-primary)', fontFamily: 'var(--sans)',
  },
  baseLayerCtrl: {
    display: 'flex', background: 'var(--overlay-bg)',
    border: '0.5px solid var(--panel-border)', borderRadius: 'var(--radius-sm)',
    boxShadow: '0 2px 8px var(--shadow)', overflow: 'hidden',
  },
  baseLayerBtn: {
    display: 'flex', alignItems: 'center', gap: 4, background: 'none',
    border: 'none', padding: '6px 10px', fontSize: 11, cursor: 'pointer',
    color: 'var(--text-secondary)', fontFamily: 'var(--sans)', transition: 'background 0.15s',
  },
  baseLayerBtnActive: { background: 'var(--accent-soft)', color: 'var(--accent-strong)' },
  zoomCtrl: {
    display: 'flex', flexDirection: 'column', background: 'var(--overlay-bg)',
    border: '0.5px solid var(--panel-border)', borderRadius: 'var(--radius-sm)',
    boxShadow: '0 2px 8px var(--shadow)', overflow: 'hidden',
  },
  zoomBtn: {
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    width: 30, height: 30, background: 'none', border: 'none',
    fontSize: 16, fontWeight: 600, cursor: 'pointer',
    color: 'var(--text-primary)', fontFamily: 'var(--sans)', lineHeight: 1,
  },
  zoomDivider: { height: '0.5px', background: 'var(--panel-border)' },
  linkStack: {
    position: 'absolute', bottom: 12, left: 12, zIndex: 1000,
    display: 'flex', flexDirection: 'column', gap: 8,
  },
  linkBtn: {
    width: 43, height: 43, borderRadius: '50%',
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    background: 'var(--overlay-bg)', border: '0.5px solid var(--panel-border)',
    boxShadow: '0 2px 8px var(--shadow)', textDecoration: 'none',
    color: 'var(--text-primary)', transition: 'background 0.15s',
  },
  hint: {
    position: 'absolute', bottom: 26, left: '50%', transform: 'translateX(-50%)',
    width: 'max-content', maxWidth: 'calc(100% - 140px)', textAlign: 'center', lineHeight: 1.4,
    background: 'rgba(15,42,54,0.82)', color: '#fff', fontFamily: 'var(--mono)',
    fontSize: 11, padding: '5px 14px', borderRadius: 20, pointerEvents: 'none',
    zIndex: 1000,
  },
  // vedle odkazů vlevo dole
  hintNarrow: { left: 66, right: 12, transform: 'none', width: 'auto', maxWidth: 'none', borderRadius: 12, padding: '6px 10px' },
  // ČÚZK inline panel
  cuzkPanel: {
    display: 'flex', alignItems: 'center', gap: 8,
    padding: '6px 12px', background: 'var(--surface)',
    borderBottom: '0.5px solid var(--panel-border)', flexShrink: 0, flexWrap: 'wrap',
  },
  cuzkLabel: { fontSize: 11, color: 'var(--text-secondary)', fontFamily: 'var(--mono)' },
  cuzkSelect: {
    fontFamily: 'var(--mono)', fontSize: 11, padding: '3px 6px',
    borderRadius: 'var(--radius-sm)', border: '0.5px solid var(--panel-border)',
    background: 'var(--panel-bg)', cursor: 'pointer',
  },
  cuzkBtn: {
    display: 'flex', alignItems: 'center', gap: 4, padding: '5px 12px',
    borderRadius: 'var(--radius-sm)', border: 'none', background: 'var(--brand-gradient)',
    color: '#fff', fontSize: 11, fontFamily: 'var(--mono)', cursor: 'pointer',
    transition: 'opacity 0.15s',
  },
  cuzkProgress: {
    flex: 1, display: 'flex', alignItems: 'center', gap: 8,
  },
  cuzkBarWrap: {
    flex: 1, height: 4, background: 'var(--panel-border)', borderRadius: 2, overflow: 'hidden', minWidth: 60,
  },
  cuzkBarFill: { height: '100%', background: 'var(--brand-gradient)', borderRadius: 2, transition: 'width 0.4s' },
  cuzkMsg: { fontFamily: 'var(--mono)', fontSize: 10, color: 'var(--text-secondary)', whiteSpace: 'nowrap' },
};

function fmtCoord(v) { return v.toFixed(4); }

// Hrubá detekce země podle středu bbox (WGS84)

// Dostupné zdroje dat
const DATA_SOURCES = [
  { key: 'auto', flag: '🌍', label: 'Automaticky', sublabel: 'podle oblasti, i přes hranice', available: true },
  { key: 'cz',  flag: '🇨🇿', label: 'ČÚZK',   sublabel: 'Česká republika',     available: true  },
  { key: 'pl',  flag: '🇵🇱', label: 'GUGiK',   sublabel: 'Polsko',             available: true  },
  { key: 'it',  flag: '🇮🇹', label: 'SITR',    sublabel: 'Sicílie (pouze DMR)',available: true  },
  { key: 'sk',  flag: '🇸🇰', label: 'ÚGKK SR', sublabel: 'Slovensko',          available: false },
  { key: 'de',  flag: '🇩🇪', label: 'Německo',  sublabel: 'všech 16 spolkových zemí', available: true },
  { key: 'ch',  flag: '🇨🇭', label: 'swisstopo', sublabel: 'Švýcarsko',          available: true  },
  { key: 'fr',  flag: '🇫🇷', label: 'IGN',      sublabel: 'Francie (LiDAR HD)', available: true  },
  { key: 'nl',  flag: '🇳🇱', label: 'AHN',      sublabel: 'Nizozemsko',         available: true  },
  { key: 'at',  flag: '🇦🇹', label: 'Rakousko', sublabel: 'Tyrolsko, Štýrsko (beta)', available: true },
];

function CountryDropdown({ country, disabled, onChange }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const ref = useRef(null);

  // Zavři při kliknutí mimo
  useEffect(() => {
    if (!open) return;
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  const current = DATA_SOURCES.find(s => s.key === country) || DATA_SOURCES[0];

  const autoTag = null;

  return (
    <div ref={ref} style={{ position: 'relative', flexShrink: 0 }}>
      {/* Trigger tlačítko */}
      <button
        disabled={disabled}
        onClick={() => setOpen(o => !o)}
        style={{
          display: 'flex', alignItems: 'center', gap: 5,
          padding: '4px 8px 4px 8px',
          fontFamily: 'var(--mono)', fontSize: 11,
          background: open ? 'var(--ink)' : 'var(--panel-bg)',
          color: open ? '#fff' : 'var(--text-primary)',
          border: '0.5px solid var(--panel-border)',
          borderRadius: 'var(--radius-sm)',
          cursor: disabled ? 'not-allowed' : 'pointer',
          opacity: disabled ? 0.6 : 1,
          transition: 'background 0.15s, color 0.15s',
          whiteSpace: 'nowrap',
        }}
      >
        <span style={{ fontSize: 14 }}>{current.flag}</span>
        <span>{t(current.label)}</span>
        {autoTag}
        <span style={{ marginLeft: 2, opacity: 0.5, fontSize: 9 }}>▾</span>
      </button>

      {/* Dropdown menu */}
      {open && (
        <div style={{
          position: 'absolute',
          top: 'calc(100% + 4px)',
          left: 0,
          background: 'var(--panel-bg)',
          border: '0.5px solid var(--panel-border)',
          borderRadius: 'var(--radius-md)',
          boxShadow: '0 4px 16px rgba(0,0,0,0.12)',
          zIndex: 2000,
          minWidth: 180,
          overflow: 'hidden',
        }}>
          {DATA_SOURCES.map((src, i) => (
            <button
              key={src.key}
              disabled={!src.available}
              onClick={() => {
                if (!src.available) return;
                onChange(src.key);
                setOpen(false);
              }}
              style={{
                display: 'flex', alignItems: 'center', gap: 10,
                width: '100%', padding: '8px 12px',
                border: 'none',
                borderBottom: i < DATA_SOURCES.length - 1 ? '0.5px solid var(--panel-border)' : 'none',
                background: src.key === country ? 'var(--accent-soft)' : 'transparent',
                cursor: src.available ? 'pointer' : 'not-allowed',
                opacity: src.available ? 1 : 0.38,
                textAlign: 'left',
                transition: 'background 0.12s',
              }}
              onMouseEnter={e => { if (src.available) e.currentTarget.style.background = src.key === country ? 'var(--accent-soft-strong)' : 'var(--surface)'; }}
              onMouseLeave={e => { e.currentTarget.style.background = src.key === country ? 'var(--accent-soft)' : 'transparent'; }}
            >
              <span style={{ fontSize: 18, lineHeight: 1 }}>{src.flag}</span>
              <div>
                <div style={{
                  fontFamily: 'var(--mono)', fontSize: 11, fontWeight: 500,
                  color: src.available ? 'var(--text-primary)' : 'var(--text-muted)',
                }}>
                  {t(src.label)}
                  {!src.available && (
                    <span style={{ marginLeft: 6, fontSize: 9, color: 'var(--text-muted)', fontWeight: 400 }}>
                      {t('připravujeme')}
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 10, color: 'var(--text-muted)', fontFamily: 'var(--mono)' }}>
                  {t(src.sublabel)}
                </div>
              </div>
              {src.key === country && (
                <span style={{ marginLeft: 'auto', color: 'var(--forest)', fontSize: 12 }}>✓</span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function MapView({ bbox, onBboxChange, onCuzkComplete, onHelp, onReport }) {
  const t = useT();
  const { lang } = useLang();
  const mapRef = useRef(null);
  const leafletRef = useRef(null);
  const rectRef = useRef(null);
  const drawState = useRef({ drawing: false, start: null });
  const [tool, setTool] = useState('pan');
  const [selectClicked, setSelectClicked] = useState(false);
  const [helpClicked, setHelpClicked] = useState(false);
  const [narrow, setNarrow] = useState(false);     // úzký panel s mapou (telefon, tablet na výšku)

  // Leaflet sám hlídá jen velikost okna, ne panelu (otočení, přepnutí záložky, lišta stahování)
  useEffect(() => {
    const el = mapRef.current;
    const o = new ResizeObserver(() => {
      if (!el.clientWidth) return;                 // schovaná záložka
      setNarrow(el.clientWidth < 560);
      if (leafletRef.current) leafletRef.current.invalidateSize();
    });
    o.observe(el);
    return () => o.disconnect();
  }, []);

  // ČÚZK state
  const [dsmType, setDsmType] = useState('DMPOK');
  const [cuzkState, setCuzkState] = useState('idle'); // idle | downloading | done | error
  const [cuzkProgress, setCuzkProgress] = useState(0);
  const [cuzkMsg, setCuzkMsg] = useState('');
  const cuzkDlIdRef = useRef(null);
  const cuzkPollRef = useRef(null);
  const cuzkCountryRef = useRef('cz');
  // Aktuální stav v refu — handlery kreslení (closure v useEffect) jinak vidí starou hodnotu
  const cuzkStateRef = useRef('idle');
  useEffect(() => { cuzkStateRef.current = cuzkState; }, [cuzkState]);

  // Detekovaná/ručně zvolená země
  const [country, setCountry] = useState('auto');

  // Podkladová vrstva mapy
  const [baseLayer, setBaseLayer] = useState('mapriot');
  const baseLayersRef = useRef({});

  useEffect(() => {
    if (!bbox && cuzkStateRef.current !== 'downloading') setCountry('auto');
  }, [bbox]);

  // Init map — přidej polygony hranic
  useEffect(() => {
    if (leafletRef.current) return;
    const map = L.map(mapRef.current, { center: [49.8, 15.5], zoom: 8, zoomControl: false });

    const osmLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: 'Tiles &copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EGP, and the GIS User Community', maxZoom: 19,
    });
    const ortofotoLayer = L.tileLayer.wms('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      layers: '0',
      format: 'image/jpeg',
      version: '1.3.0',
      crs: L.CRS.EPSG3857,
      transparent: false,
      attribution: '© ČÚZK',
      maxZoom: 19,
    });
    const mapriotApiKey = process.env.REACT_APP_MAPRIOT_API_KEY;
    const mapriotLayer = L.tileLayer(
      `https://api.mapriot.com/styles/outdoor/raster/{z}/{x}/{y}?apiKey=${mapriotApiKey || ''}`,
      {
        attribution:
          '<a href="https://mapriot.com/copyright" target="_blank">© MapRiot.com</a> ' +
          '<a href="https://www.openstreetmap.org/copyright" target="_blank">© OpenStreetMap contributors</a>',
        maxZoom: 19,
      }
    );
    baseLayersRef.current = {  ortofoto: ortofotoLayer, osm: osmLayer, mapriot: mapriotLayer };
    osmLayer.addTo(map);

    const layersRef = { current: [] };

    // Oblasti s daty: neviditelné, jen tooltip. Oblasti BEZ dat: šedý polygon.
    const styleAvail   = { color: '#ffffff00', weight: 0, fillColor: '#ffffff00', fillOpacity: 0.0, interactive: true };
    const styleNoData  = { color: '#6b7280', weight: 0.6, opacity: 0.6, fillColor: '#6b7280', fillOpacity: 0.35, interactive: true };

    const entries = [
      ...COVERAGE.available.map(e => ({ geometry: e.geometry, style: styleAvail, tooltip: () => tr('{flag} {label} — data dostupná', { flag: e.flag, label: tr(e.label) }) })),
      { geometry: COVERAGE.unavailable, style: styleNoData, tooltip: () => tr('Pro tuto oblast nejsou dostupná výšková data (DMR/DMP)') },
    ];

    entries.forEach(({ geometry, style, tooltip }) => {
      const layer = L.geoJSON(geometry, { style: () => style, interactive: !!tooltip });
      if (tooltip) {
        layer.bindTooltip(tooltip(), { sticky: true, className: 'map-country-tooltip' });
        layer._tooltipFn = tooltip;
        layer._tooltipContent = tooltip();  // ulož pro pozdější obnovení
      }
      layer.addTo(map);
      layersRef.current.push(layer);
    });

    // Ref na layers pro vypínání tooltipů
    map._countryLayers = layersRef.current;

    leafletRef.current = map;
    return () => { map.remove(); leafletRef.current = null; };
  }, []);

  // Přepínání podkladové vrstvy (mapa / ortofoto)
  useEffect(() => {
    const map = leafletRef.current;
    if (!map) return;
    Object.entries(baseLayersRef.current).forEach(([key, layer]) => {
      if (key === baseLayer) {
        if (!map.hasLayer(layer)) layer.addTo(map);
      } else if (map.hasLayer(layer)) {
        map.removeLayer(layer);
      }
    });
  }, [baseLayer]);

  // Draw bbox
  useEffect(() => {
    const map = leafletRef.current;
    if (!map) return;
    if (rectRef.current) { rectRef.current.remove(); rectRef.current = null; }
    if (bbox) {
      rectRef.current = L.rectangle(
        [[bbox.min_lat, bbox.min_lon], [bbox.max_lat, bbox.max_lon]],
        { color: '#1DA8D8', weight: 2, dashArray: '6 4', fillColor: '#1DA8D8', fillOpacity: 0.07 }
      ).addTo(map);
    }
  }, [bbox]);

  // Popisky oblastí v aktuálním jazyce
  useEffect(() => {
    const map = leafletRef.current;
    if (!map || !map._countryLayers) return;
    map._countryLayers.forEach((layer) => {
      if (!layer._tooltipFn) return;
      layer._tooltipContent = layer._tooltipFn();
      if (layer.getTooltip()) layer.setTooltipContent(layer._tooltipContent);
    });
  }, [lang]);

  // Vypni tooltips při výběru oblasti (tool=select)
  useEffect(() => {
    const map = leafletRef.current;
    if (!map || !map._countryLayers) return;
    map._countryLayers.forEach(layer => {
      if (tool === 'select') {
        layer.unbindTooltip();
      } else if (layer._tooltipContent) {
        layer.bindTooltip(layer._tooltipContent, { sticky: true, className: 'map-country-tooltip' });
      }
    });
  }, [tool]);

  // Tool mouse handlers
  useEffect(() => {
    const map = leafletRef.current;
    if (!map) return;
    const container = map.getContainer();

    if (tool === 'pan') {
      map.dragging.enable();
      container.style.cursor = '';
      return;
    }

    map.dragging.disable();
    container.style.cursor = 'crosshair';

    let startLatLng = null;
    let tempRect = null;

    // Pomocná funkce — převede touch pozici na LatLng
    function touchToLatLng(touch) {
      const rect = container.getBoundingClientRect();
      const point = L.point(
        touch.clientX - rect.left,
        touch.clientY - rect.top
      );
      return map.containerPointToLatLng(point);
    }

    // Nový výběr oblasti nesmí shodit běžící stahování — to ruší jen tlačítko „✕ Zrušit“
    function resetDownloadUiIfIdle() {
      if (cuzkStateRef.current === 'downloading') return;
      setCuzkState('idle');
      setCuzkProgress(0);
      setCuzkMsg('');
    }

    function onMouseDown(e) {
      startLatLng = e.latlng;
      if (rectRef.current) { rectRef.current.remove(); rectRef.current = null; }
      if (tempRect) { tempRect.remove(); tempRect = null; }
      drawState.current.drawing = true;
      resetDownloadUiIfIdle();
    }
    function onMouseMove(e) {
      if (!drawState.current.drawing || !startLatLng) return;
      if (tempRect) tempRect.remove();
      tempRect = L.rectangle([startLatLng, e.latlng], {
        color: '#1DA8D8', weight: 1.5, dashArray: '5 3', fillOpacity: 0.05,
      }).addTo(map);
    }
    function onMouseUp(e) {
      if (!drawState.current.drawing || !startLatLng) return;
      drawState.current.drawing = false;
      if (tempRect) { tempRect.remove(); tempRect = null; }
      const b = {
        min_lat: Math.min(startLatLng.lat, e.latlng.lat),
        max_lat: Math.max(startLatLng.lat, e.latlng.lat),
        min_lon: Math.min(startLatLng.lng, e.latlng.lng),
        max_lon: Math.max(startLatLng.lng, e.latlng.lng),
      };
      if (b.max_lat - b.min_lat < 0.001 || b.max_lon - b.min_lon < 0.001) { startLatLng = null; return; }
      rectRef.current = L.rectangle(
        [[b.min_lat, b.min_lon], [b.max_lat, b.max_lon]],
        { color: '#1DA8D8', weight: 2, dashArray: '6 4', fillOpacity: 0.07 }
      ).addTo(map);
      onBboxChange(b);
      startLatLng = null;
    }

    // Touch handlery pro mobil
    function onTouchStart(e) {
      if (e.touches.length !== 1) return;
      e.preventDefault();
      const latlng = touchToLatLng(e.touches[0]);
      if (rectRef.current) { rectRef.current.remove(); rectRef.current = null; }
      if (tempRect) { tempRect.remove(); tempRect = null; }
      startLatLng = latlng;
      drawState.current.drawing = true;
      resetDownloadUiIfIdle();
    }
    function onTouchMove(e) {
      if (!drawState.current.drawing || !startLatLng || e.touches.length !== 1) return;
      e.preventDefault();
      const latlng = touchToLatLng(e.touches[0]);
      if (tempRect) tempRect.remove();
      tempRect = L.rectangle([startLatLng, latlng], {
        color: '#1DA8D8', weight: 2, dashArray: '5 3', fillOpacity: 0.06,
      }).addTo(map);
    }
    function onTouchEnd(e) {
      if (!drawState.current.drawing || !startLatLng) return;
      e.preventDefault();
      drawState.current.drawing = false;
      const lastTouch = e.changedTouches[0];
      const latlng = touchToLatLng(lastTouch);
      if (tempRect) { tempRect.remove(); tempRect = null; }
      const b = {
        min_lat: Math.min(startLatLng.lat, latlng.lat),
        max_lat: Math.max(startLatLng.lat, latlng.lat),
        min_lon: Math.min(startLatLng.lng, latlng.lng),
        max_lon: Math.max(startLatLng.lng, latlng.lng),
      };
      if (b.max_lat - b.min_lat < 0.001 || b.max_lon - b.min_lon < 0.001) { startLatLng = null; return; }
      rectRef.current = L.rectangle(
        [[b.min_lat, b.min_lon], [b.max_lat, b.max_lon]],
        { color: '#1DA8D8', weight: 2, dashArray: '6 4', fillOpacity: 0.07 }
      ).addTo(map);
      onBboxChange(b);
      startLatLng = null;
    }

    map.on('mousedown', onMouseDown);
    map.on('mousemove', onMouseMove);
    map.on('mouseup', onMouseUp);
    // Touch eventy přidáme přímo na container (ne přes Leaflet)
    container.addEventListener('touchstart', onTouchStart, { passive: false });
    container.addEventListener('touchmove', onTouchMove, { passive: false });
    container.addEventListener('touchend', onTouchEnd, { passive: false });

    return () => {
      map.off('mousedown', onMouseDown);
      map.off('mousemove', onMouseMove);
      map.off('mouseup', onMouseUp);
      container.removeEventListener('touchstart', onTouchStart);
      container.removeEventListener('touchmove', onTouchMove);
      container.removeEventListener('touchend', onTouchEnd);
      if (tempRect) tempRect.remove();
      container.style.cursor = '';
      map.dragging.enable();
    };
  }, [tool, onBboxChange]);

  const clearBbox = () => {
    if (rectRef.current) { rectRef.current.remove(); rectRef.current = null; }
    onBboxChange(null);
    if (cuzkStateRef.current !== 'downloading') setCuzkState('idle');
  };

  // ČÚZK stahování s pollingem
  const handleCuzkDownload = useCallback(async () => {
    if (!bbox || cuzkState === 'downloading') return;
    setCuzkState('downloading');
    setCuzkProgress(5);
    setCuzkMsg(tr('Spouštím stahování...'));
    cuzkCountryRef.current = 'cz';

    let dlId = null;
    try {
      const { download_id } = await startCuzkDownload(bbox, dsmType);
      dlId = download_id;
      cuzkDlIdRef.current = dlId;
    } catch (err) {
      setCuzkMsg(tr('Chyba: {msg}', { msg: err.response?.data?.detail || err.message }));
      setCuzkState('error');
      return;
    }

    // Polling každé 3 sekundy
    const poll = setInterval(async () => {
      try {
        const s = await getCuzkStatus(dlId);
        setCuzkProgress(s.progress || 0);
        setCuzkMsg(tServer(s.step) || '');

        if (s.status === 'done') {
          clearInterval(poll);
          setCuzkState('done');
          setCuzkProgress(100);
          setCuzkMsg(tr('✓ Hotovo'));
          if (onCuzkComplete) onCuzkComplete(s.dmr_path, s.dmp_path, 'EPSG:5514', 'server_path');
        } else if (s.status === 'error') {
          clearInterval(poll);
          setCuzkMsg(tr('Chyba: {msg}', { msg: s.error || s.step }));
          setCuzkState('error');
        } else if (s.status === 'cancelled') {
          clearInterval(poll);
          setCuzkMsg(tr('Zrušeno.'));
          setCuzkState('idle');
        }
      } catch (pollErr) {
        clearInterval(poll);
        setCuzkMsg(tr('Chyba připojení: {msg}', { msg: pollErr.message }));
        setCuzkState('error');
      }
    }, 3000);
    cuzkPollRef.current = poll;
  }, [bbox, dsmType, cuzkState, onCuzkComplete]);

  // Polsko stahování s pollingem
  const handlePolandDownload = useCallback(async () => {
    if (!bbox || cuzkState === 'downloading') return;
    setCuzkState('downloading');
    setCuzkProgress(5);
    setCuzkMsg(tr('Spouštím stahování z GUGiK...'));
    cuzkCountryRef.current = 'pl';

    let dlId = null;
    try {
      const { download_id } = await startPolandDownload(bbox, true);
      dlId = download_id;
      cuzkDlIdRef.current = dlId;
    } catch (err) {
      setCuzkMsg(tr('Chyba: {msg}', { msg: err.response?.data?.detail || err.message }));
      setCuzkState('error');
      return;
    }

    const poll = setInterval(async () => {
      try {
        const s = await getPolandStatus(dlId);
        setCuzkProgress(s.progress || 0);
        setCuzkMsg(tServer(s.step) || '');

        if (s.status === 'done') {
          clearInterval(poll);
          setCuzkMsg(tr('Hotovo!'));
          setCuzkState('done');
          setCuzkProgress(100);
          // Předej serverové cesty přímo — nepotřebujeme stahovat blob přes browser
          const dmrServerPath = s.dmr_path;
          const dmpServerPath = s.dmp_path || null;
          const crs = s.crs || 'EPSG:2180';
          if (onCuzkComplete) onCuzkComplete(dmrServerPath, dmpServerPath, crs, 'server_path');
        } else if (s.status === 'error') {
          clearInterval(poll);
          setCuzkMsg(tr('Chyba: {msg}', { msg: s.error || s.step }));
          setCuzkState('error');
        } else if (s.status === 'cancelled') {
          clearInterval(poll);
          setCuzkMsg(tr('Zrušeno.'));
          setCuzkState('idle');
        }
      } catch (pollErr) {
        clearInterval(poll);
        setCuzkMsg(tr('Chyba připojení: {msg}', { msg: pollErr.message }));
        setCuzkState('error');
      }
    }, 3000);
    cuzkPollRef.current = poll;
  }, [bbox, cuzkState, onCuzkComplete]);

  // Itálie (Sicílie) stahování s pollingem
  const handleItalyDownload = useCallback(async () => {
    if (!bbox || cuzkState === 'downloading') return;
    setCuzkState('downloading');
    setCuzkProgress(5);
    setCuzkMsg(tr('Spouštím stahování ze SITR...'));
    cuzkCountryRef.current = 'it';

    let dlId = null;
    try {
      const { download_id } = await startItalyDownload(bbox);
      dlId = download_id;
      cuzkDlIdRef.current = dlId;
    } catch (err) {
      setCuzkMsg(tr('Chyba: {msg}', { msg: err.response?.data?.detail || err.message }));
      setCuzkState('error');
      return;
    }

    const poll = setInterval(async () => {
      try {
        const s = await getItalyStatus(dlId);
        setCuzkProgress(s.progress || 0);
        setCuzkMsg(tServer(s.step) || '');

        if (s.status === 'done') {
          clearInterval(poll);
          setCuzkMsg(tr('Hotovo! (bez DSM — SITR ho nepublikuje)'));
          setCuzkState('done');
          setCuzkProgress(100);
          const dmrServerPath = s.dmr_path;
          const crs = s.crs || 'EPSG:25833';
          // dmp_path je vždy prázdný — pipeline poběží bez vegetace
          if (onCuzkComplete) onCuzkComplete(dmrServerPath, null, crs, 'server_path');
        } else if (s.status === 'error') {
          clearInterval(poll);
          setCuzkMsg(tr('Chyba: {msg}', { msg: s.error || s.step }));
          setCuzkState('error');
        } else if (s.status === 'cancelled') {
          clearInterval(poll);
          setCuzkMsg(tr('Zrušeno.'));
          setCuzkState('idle');
        }
      } catch (pollErr) {
        clearInterval(poll);
        setCuzkMsg(tr('Chyba připojení: {msg}', { msg: pollErr.message }));
        setCuzkState('error');
      }
    }, 3000);
    cuzkPollRef.current = poll;
  }, [bbox, cuzkState, onCuzkComplete]);

  // Automatické stahování (podle oblasti / jedné skupiny zdrojů) s pollingem
  const handleAutoDownload = useCallback(async (group = null) => {
    if (!bbox || cuzkState === 'downloading') return;
    setCuzkState('downloading');
    setCuzkProgress(5);
    setCuzkMsg(tr('Hledám zdroje pro oblast...'));
    cuzkCountryRef.current = 'auto';

    let dlId = null;
    try {
      const { download_id } = await startAutoDownload(bbox, dsmType, group);
      dlId = download_id;
      cuzkDlIdRef.current = dlId;
    } catch (err) {
      setCuzkMsg(tr('Chyba: {msg}', { msg: err.response?.data?.detail || err.message }));
      setCuzkState('error');
      return;
    }

    const poll = setInterval(async () => {
      try {
        const s = await getAutoStatus(dlId);
        setCuzkProgress(s.progress || 0);
        setCuzkMsg(tServer(s.step) || '');

        if (s.status === 'done') {
          clearInterval(poll);
          setCuzkMsg(s.dmp_path ? tr('Hotovo!') : tr('Hotovo! (bez DSM)'));
          setCuzkState('done');
          setCuzkProgress(100);
          if (onCuzkComplete) onCuzkComplete(s.dmr_path, s.dmp_path || null, s.crs, 'server_path');
        } else if (s.status === 'error') {
          clearInterval(poll);
          setCuzkMsg(tr('Chyba: {msg}', { msg: s.error || s.step }));
          setCuzkState('error');
        } else if (s.status === 'cancelled') {
          clearInterval(poll);
          setCuzkMsg(tr('Zrušeno.'));
          setCuzkState('idle');
        }
      } catch (pollErr) {
        clearInterval(poll);
        setCuzkMsg(tr('Chyba připojení: {msg}', { msg: pollErr.message }));
        setCuzkState('error');
      }
    }, 3000);
    cuzkPollRef.current = poll;
  }, [bbox, dsmType, cuzkState, onCuzkComplete]);

  // Spuštění stahování podle zvoleného zdroje
  const startDownload = () => (
    bboxTooBig ? undefined :
    country === 'cz' ? handleCuzkDownload() :
    country === 'pl' ? handlePolandDownload() :
    country === 'it' ? handleItalyDownload() :
    handleAutoDownload(country === 'auto' ? null : country)
  );

  // Zrušení probíhajícího stahování DMR/DMP (server přeruší stahování a smaže rozdělané soubory)
  const handleCancelDownload = useCallback(async () => {
    const dlId = cuzkDlIdRef.current;
    if (!dlId) return;
    setCuzkMsg(tr('Ruším stahování...'));
    try {
      if (cuzkCountryRef.current === 'cz') await cancelCuzkDownload(dlId);
      else if (cuzkCountryRef.current === 'pl') await cancelPolandDownload(dlId);
      else if (cuzkCountryRef.current === 'it') await cancelItalyDownload(dlId);
      else if (cuzkCountryRef.current === 'auto') await cancelAutoDownload(dlId);
    } catch (err) {
      // Job už mohl mezitím doběhnout / zaniknout — polling to stejně odchytí
      console.warn('Zrušení stahování selhalo:', err.message);
    }
    // Polling dál běží a jakmile server zapíše status "cancelled", nastaví stav sám;
    // pro okamžitou odezvu v UI zastavíme i lokální interval.
    if (cuzkPollRef.current) {
      clearInterval(cuzkPollRef.current);
      cuzkPollRef.current = null;
    }
    setCuzkState('idle');
    setCuzkProgress(0);
    setCuzkMsg(tr('Zrušeno.'));
  }, []);

  const bboxLabel = bbox
    ? `${fmtCoord(bbox.min_lat)}–${fmtCoord(bbox.max_lat)} N · ${fmtCoord(bbox.min_lon)}–${fmtCoord(bbox.max_lon)} E`
    : '';

  const kmLat = bbox ? ((bbox.max_lat - bbox.min_lat) * 111).toFixed(1) : null;
  const kmLon = bbox ? ((bbox.max_lon - bbox.min_lon) * 111 * Math.cos((bbox.min_lat + bbox.max_lat) / 2 * Math.PI / 180)).toFixed(1) : null;
  const bboxTooBig = Boolean(bbox) && (Number(kmLat) > MAX_BBOX_SIDE_KM || Number(kmLon) > MAX_BBOX_SIDE_KM);

  return (
    <div style={S.wrap}>
      {/* Toolbar — zobrazí se jen po výběru oblasti */}
      {bbox && (
        <div style={{
          ...S.toolbar,
          padding: narrow ? '4px 12px' : '8px 12px',
          gap: narrow ? 8 : 6,
          ...(narrow ? { flexWrap: 'nowrap' } : {}),
        }}>
          <button className="tap" style={{
            ...S.toolBtn,
            padding: narrow ? '6px 8px' : '4px 10px',
          }} onClick={clearBbox}>×</button>
          {bboxLabel && (
            <span style={{ ...S.bboxInfo, ...(narrow ? { flex: 1, minWidth: 0, fontSize: 9 } : {}) }}>
              {bboxLabel}
              {kmLat && <span style={{ marginLeft: 6, color: 'var(--text-muted)' }}>~{kmLat}×{kmLon} km</span>}
            </span>
          )}
        </div>
      )}

      {/* Download panel — zobrazí se po výběru oblasti, a během stahování vždy (kvůli tlačítku Zrušit) */}
      {(bbox || cuzkState === 'downloading') && (
        <div style={{
          ...S.cuzkPanel,
          gap: narrow ? 6 : 8,
          padding: narrow ? '8px 12px' : '6px 12px',
        }}>
          {/* Dropdown výběr zdroje dat */}
          <CountryDropdown
            country={country}
            disabled={cuzkState === 'downloading'}
            onChange={(c) => { setCountry(c); setCuzkState('idle'); }}
          />

          {!narrow && <div style={{ width: '0.5px', height: 16, background: 'var(--panel-border)', flexShrink: 0 }} />}

          {/* CZ-specifické: výběr DSM typu */}
          {(country === 'cz' || country === 'auto') && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
              <span style={S.cuzkLabel}>{country === 'auto' ? t('DSM (ČR):') : 'DSM:'}</span>
              <select
                style={S.cuzkSelect}
                value={dsmType}
                onChange={(e) => setDsmType(e.target.value)}
                disabled={cuzkState === 'downloading'}
              >
                <option value="DMPOK">{t('DMP OK (doporučeno)')}</option>
                <option value="DMP1G">DMP 1G</option>
              </select>
            </div>
          )}

          {/* PL-specifické: info */}
          {country === 'pl' && (
            <span style={{ ...S.cuzkLabel, fontStyle: 'italic' }}>LiDAR · EPSG:2180</span>
          )}

          {/* IT-specifické: info */}
          {country === 'it' && (
            <span style={{ ...S.cuzkLabel, fontStyle: 'italic' }}>{t('DTM 2m · EPSG:25833 · bez DSM')}</span>
          )}

          {/* Rastrové zdroje: info */}
          {['de', 'ch', 'fr', 'nl', 'at'].includes(country) && (
            <span style={{ ...S.cuzkLabel, fontStyle: 'italic' }}>{t('DMR + DMP')} · 1m · max 25 km²</span>
          )}

          {/* Příliš velká oblast — stahování je zablokované */}
          {bboxTooBig && cuzkState !== 'downloading' && (
            <span style={{ ...S.cuzkMsg, color: 'var(--rock)', whiteSpace: narrow ? 'normal' : 'nowrap' }}>
              {t('Oblast je příliš velká ({w} × {h} km), max. {max} × {max} km', { w: kmLon, h: kmLat, max: MAX_BBOX_SIDE_KM })}
            </span>
          )}

          {/* Tlačítko stáhnout */}
          {cuzkState === 'idle' && (
            <button className="tap" style={{
              ...S.cuzkBtn,
              justifyContent: 'center',
              width: narrow ? '100%' : 'auto',
              padding: narrow ? '8px 12px' : '5px 12px',
              ...(bboxTooBig ? { opacity: 0.4, cursor: 'not-allowed' } : {}),
            }} disabled={bboxTooBig} onClick={
              startDownload
            }>
              ↓ {t('Stáhnout DMR + DMP')}
            </button>
          )}

          {cuzkState === 'downloading' && (
            <div style={{ ...S.cuzkProgress, ...(narrow ? { flexBasis: '100%' } : {}) }}>
              <div style={S.cuzkBarWrap}>
                <div style={{ ...S.cuzkBarFill, width: `${cuzkProgress}%` }} />
              </div>
              <span style={{ ...S.cuzkMsg, whiteSpace: narrow ? 'normal' : 'nowrap' }}>{cuzkMsg}</span>
              <button style={{ ...S.cuzkBtn, background: 'var(--text-secondary)' }}
                onClick={handleCancelDownload}>
                ✕ {t('Zrušit')}
              </button>
            </div>
          )}

          {cuzkState === 'done' && (
            <span style={{ ...S.cuzkMsg, color: 'var(--forest)' }}>✓ {t('Staženo')}</span>
          )}

          {cuzkState === 'error' && (
            <>
              <span style={{ ...S.cuzkMsg, color: 'var(--rock)' }}>{cuzkMsg}</span>
              <button style={{ ...S.cuzkBtn, background: 'var(--text-secondary)',
                ...(bboxTooBig ? { opacity: 0.4, cursor: 'not-allowed' } : {}) }}
                disabled={bboxTooBig}
                onClick={
                  startDownload
                }>
                {t('Zkusit znovu')}
              </button>
              {onReport && (
                <button
                  style={{ ...S.cuzkBtn, background: 'none', color: 'var(--rock)', border: '0.5px solid var(--rock)' }}
                  onClick={() => onReport({
                    kind: 'job_error',
                    context: {
                      download_id: cuzkDlIdRef.current || undefined,
                      download_kind: { cz: 'cuzk', pl: 'poland', auto: 'auto' }[cuzkCountryRef.current],
                      error: cuzkMsg,
                      bbox: bbox || undefined,
                      log: [`source=${country}`, `dsm=${dsmType}`, cuzkMsg],
                    },
                  })}
                >
                  ⚠ {t('Nahlásit chybu')}
                </button>
              )}
            </>
          )}
        </div>
      )}

      {/* Mapa */}
      <div style={S.mapContainer}>
        <div ref={mapRef} style={{ width: '100%', height: '100%' }} />

        {/* Nástroje Posun/Výběr — plovoucí nad mapou, vlevo nahoře */}
        <div style={S.toolCtrl}>
          <button
            className="tap"
            style={{ ...S.toolCtrlBtn, ...(tool === 'pan' ? S.toolCtrlBtnActive : {}) }}
            onClick={() => setTool('pan')}
          >{narrow ? '✋' : `✋ ${t('Posun')}`}</button>
          <button
            data-tour="select"
            className={`tap${selectClicked ? '' : ' select-pulse'}`}
            style={{ ...S.toolCtrlBtn, ...(tool === 'select' ? S.toolCtrlBtnActive : {}) }}
            onClick={() => { setTool('select'); setSelectClicked(true); }}
          >{narrow ? '⬜' : `⬜ ${t('Výběr oblasti')}`}</button>
        </div>

        {/* Podklad, zoom a nápověda — jeden svislý sloupec vpravo nahoře, bez ruční pixelové matematiky */}
        <div style={S.rightStack}>
          <div style={S.baseLayerCtrl}>
            <button
              className="tap"
              style={{ ...S.baseLayerBtn, ...(baseLayer === 'mapriot' ? S.baseLayerBtnActive : {}) }}
              onClick={() => setBaseLayer('mapriot')}
            >{narrow ? '🗺️' : `🗺️ ${t('Mapa')}`}</button>
            {/* Basic OSM basemap
            <button
              style={{ ...S.baseLayerBtn, ...(baseLayer === 'osm' ? S.baseLayerBtnActive : {}) }}
              onClick={() => setBaseLayer('osm')}
            >{narrow ? '🗺' : '🗺 Mapa'}</button>
            */}
            <button
              className="tap"
              style={{ ...S.baseLayerBtn, ...(baseLayer === 'ortofoto' ? S.baseLayerBtnActive : {}) }}
              onClick={() => setBaseLayer('ortofoto')}
            >{narrow ? '🛰️' : `🛰️ ${t('Ortofoto')}`}</button>
            
          </div>

          <div style={S.zoomCtrl}>
            <button className="tap" style={S.zoomBtn} onClick={() => leafletRef.current && leafletRef.current.zoomIn()}>+</button>
            <div style={S.zoomDivider} />
            <button className="tap" style={S.zoomBtn} onClick={() => leafletRef.current && leafletRef.current.zoomOut()}>−</button>
          </div>

          <button
            className={!helpClicked ? 'select-pulse' : ''}
            style={S.helpBtn}
            onClick={() => { setHelpClicked(true); onHelp(); }}
            title={t('Jak na to?')}
          >?</button>
        </div>

        {tool === 'pan' && !bbox && (
          <div style={{ ...S.hint, ...(narrow ? S.hintNarrow : {}) }}>{t('Vyberte oblast – nástroj Výběr oblasti')}</div>
        )}
        {tool === 'select' && !bbox && (
          <div style={{ ...S.hint, ...(narrow ? S.hintNarrow : {}) }}>{t('Tažením vyberte oblast — pak stáhněte data a ta se sama nahrají jako vstupní')}</div>
        )}

        {/* Externí odkazy — plovoucí nad mapou, vlevo dole */}
        <div style={narrow ? { ...S.linkStack, bottom: 26 } : S.linkStack}>
          <a
            href="https://github.com/pkubecek/omapmaker-webapp"
            target="_blank"
            rel="noopener noreferrer"
            style={S.linkBtn}
            title={t('GitHub — zdrojový kód')}
          >
            <img src="https://github.com/favicon.ico" alt="GitHub" width="25" height="25" className="icon-invert-dark" />
          </a>
          <a
            href="https://mapy.ceskyorientak.cz/"
            target="_blank"
            rel="noopener noreferrer"
            style={S.linkBtn}
            title={t('Mapový portál ČSOS')}
          >
            <img src="https://mapy.ceskyorientak.cz/favicon.ico" alt={t('Mapový portál ČSOS')} width="25" height="25" />
          </a>
        </div>
      </div>
    </div>
  );
}
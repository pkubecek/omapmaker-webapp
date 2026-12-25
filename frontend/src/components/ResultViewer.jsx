import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import MapCanvas from './MapCanvas';
import LayerSelector from './LayerSelector';
import VectorMap, { tunedCodes } from './VectorMap';
import TuningPanel from './TuningPanel';
import { MAP_PAPER } from './VectorPreview';
import { downloadFile } from '../api';
import { useBreakpoint } from '../hooks/useBreakpoint';
import { tServer, useT } from '../i18n';

const S = {
  overlay: {
    position: 'fixed', inset: 0, zIndex: 2000,
    background: 'rgba(15,42,54,0.6)',
    display: 'flex', alignItems: 'center', justifyContent: 'center',
  },
  modal: {
    background: 'var(--panel-bg)', color: 'var(--text-primary)',
    display: 'flex', flexDirection: 'column', overflow: 'hidden',
    boxShadow: '0 12px 48px rgba(0,0,0,0.3)',
  },
  header: {
    display: 'flex', alignItems: 'center', gap: 12, padding: '10px 14px',
    borderBottom: '3px solid transparent', borderImage: 'var(--brand-gradient) 1',
    flexShrink: 0,
  },
  title: { fontFamily: 'var(--heading)', fontWeight: 700, fontSize: 15, flex: 1, minWidth: 0 },
  seg: {
    display: 'flex', border: '0.5px solid var(--panel-border)',
    borderRadius: 'var(--radius-sm)', overflow: 'hidden', flexShrink: 0,
  },
  segBtn: {
    padding: '5px 12px', fontSize: 11, fontFamily: 'var(--mono)', border: 'none',
    background: 'none', color: 'var(--text-secondary)', cursor: 'pointer',
  },
  segBtnActive: { background: 'var(--accent-soft)', color: 'var(--accent-strong)' },
  close: {
    background: 'none', border: 'none', color: 'var(--text-secondary)',
    fontSize: 24, lineHeight: 1, cursor: 'pointer', padding: '0 4px', flexShrink: 0,
  },
  body: { flex: 1, display: 'flex', minHeight: 0 },
  mapArea: { flex: 1, minWidth: 0, minHeight: 0, position: 'relative' },
  side: {
    background: 'var(--panel-bg)', overflowY: 'auto', flexShrink: 0,
    display: 'flex', flexDirection: 'column',
  },
  section: { breakInside: 'avoid', padding: '12px 14px', borderBottom: '0.5px solid var(--panel-border)' },
  label: {
    fontFamily: 'var(--mono)', fontSize: 10, letterSpacing: '0.08em',
    textTransform: 'uppercase', color: 'var(--text-muted)', marginBottom: 8,
  },
  hint: { fontSize: 10, color: 'var(--text-muted)', fontFamily: 'var(--mono)', lineHeight: 1.5, marginTop: 8 },
  btn: {
    display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6,
    width: '100%', padding: '8px 0', marginBottom: 6, borderRadius: 'var(--radius-md)',
    fontSize: 12, fontFamily: 'var(--sans)', textDecoration: 'none', cursor: 'pointer',
    border: '0.5px solid var(--panel-border)', background: 'none', color: 'var(--text-primary)',
  },
  btnPrimary: { background: 'var(--brand-gradient)', color: '#fff', border: 'none', fontWeight: 600 },
  center: {
    position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
    color: '#777', fontFamily: 'var(--mono)', fontSize: 12, background: MAP_PAPER,
  },
};

// Načte rozměry PNG, aby šel vložit do SVG plátna jako <image>
function useImageSize(url) {
  const [size, setSize] = useState(null);
  useEffect(() => {
    if (!url) { setSize(null); return undefined; }
    let alive = true;
    setSize(null);
    const img = new Image();
    img.onload = () => alive && setSize({ w: img.naturalWidth, h: img.naturalHeight });
    img.onerror = () => alive && setSize({ error: true });
    img.src = url;
    return () => { alive = false; };
  }, [url]);
  return size;
}

export default function ResultViewer({
  onClose, vectorData, vectorsLoading, symbolColors,
  selectedCodes, onSelectedChange, pngUrl, pngZipUrl, gpkgUrl, onRenderCustom, exporting, tuning, scale,
}) {
  const t = useT();
  const [mode, setMode] = useState(vectorData ? 'vectors' : 'png');
  const hasFilter = selectedCodes !== null;
  const imgSize = useImageSize(mode === 'png' ? pngUrl : null);

  // Jakmile dorazí vektory, přepni na ně (okno se otevírá hned po dokončení jobu)
  useEffect(() => { if (vectorData) setMode('vectors'); }, [vectorData]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Stahování přes fetch, ne navigací — chybová odpověď backendu by jinak
  // odvedla stránku pryč, spustila 'pagehide' → release a smazala job.
  const [dlBusy, setDlBusy] = useState(null);
  const [dlError, setDlError] = useState(null);
  const handleDownload = (url, filename) => async (e) => {
    e.preventDefault();
    if (dlBusy) return;
    setDlBusy(filename);
    setDlError(null);
    try {
      await downloadFile(url, filename);
    } catch (err) {
      console.error('Stažení selhalo', err);
      setDlError(tServer(err.message) || t('Stažení selhalo'));
    } finally {
      setDlBusy(null);
    }
  };

  const extraCodes = useMemo(() => tunedCodes(tuning.results), [tuning.results]);
  // server nesmí vykreslovat výběr, zrovna když přepisuje soubory mapy
  const renderBlocked = exporting || tuning.apply.status === 'running';

  const handleRender = async () => {
    await onRenderCustom();
    setMode('png');
  };

  const { mode: device, width, landscape } = useBreakpoint();
  const stacked = !landscape && width < 1000;      // displej na výšku → ovládání pod mapou
  const modalStyle = device === 'phone'
    ? { ...S.modal, width: '100%', height: '100%' }
    : { ...S.modal, width: 'min(1500px, 96%)', height: '94%', borderRadius: 'var(--radius-lg)' };
  const bodyStyle = stacked ? { ...S.body, flexDirection: 'column' } : S.body;
  const sideStyle = stacked
    ? { ...S.side, maxHeight: '42%', borderTop: '0.5px solid var(--panel-border)' }
    : { ...S.side, width: device === 'phone' ? 270 : 300, borderLeft: '0.5px solid var(--panel-border)' };

  let mapContent;
  if (mode === 'vectors') {
    mapContent = vectorData?.features?.length ? (
      <VectorMap vectorData={vectorData} tuned={tuning.results} tuneHead={tuning.head}
        selectedCodes={selectedCodes} symbolColors={symbolColors} scale={scale} />
    ) : (
      <div style={S.center}>{vectorsLoading ? t('Načítám vektorová data…') : t('Vektorová data nejsou k dispozici')}</div>
    );
  } else if (!imgSize) {
    mapContent = <div style={S.center}>{t('Načítám PNG…')}</div>;
  } else if (imgSize.error) {
    mapContent = <div style={S.center}>{t('PNG se nepodařilo načíst')}</div>;
  } else {
    mapContent = (
      <MapCanvas contentWidth={imgSize.w} contentHeight={imgSize.h} background="#e9ecec" resetKey={pngUrl}>
        <image href={pngUrl} x={0} y={0} width={imgSize.w} height={imgSize.h} />
      </MapCanvas>
    );
  }

  // Mimo panel Výstup, který může být na telefonu zrovna schovaný
  return createPortal(
    <div className="safe-area" style={S.overlay} onClick={onClose}>
      <div style={modalStyle} onClick={(e) => e.stopPropagation()} role="dialog" aria-label={t('Výsledná mapa')}>
        <div style={S.header}>
          <div style={S.title}>{t('Výsledná mapa')}</div>
          <div style={S.seg}>
            <button
              className="tap"
              style={{ ...S.segBtn, ...(mode === 'vectors' ? S.segBtnActive : {}) }}
              onClick={() => setMode('vectors')}
              disabled={!vectorData}
              title={t('Vektorový náhled — vrstvy jde zapínat a vypínat')}
            >{t('Vektor')}</button>
            <button
              className="tap"
              style={{ ...S.segBtn, ...(mode === 'png' ? S.segBtnActive : {}) }}
              onClick={() => setMode('png')}
              title={t('PNG s plnou ISOM specifikací')}
            >PNG</button>
          </div>
          <button className="tap" style={S.close} onClick={onClose} title={t('Zavřít (Esc)')}>×</button>
        </div>

        <div style={bodyStyle}>
          <div style={S.mapArea}>{mapContent}</div>

          <div style={sideStyle}>
           <div style={stacked ? { columnWidth: 300, columnGap: 0 } : undefined}>
            {vectorData && mode === 'vectors' && (
              <div style={{ ...S.section, breakInside: 'auto' }}>
                <div style={S.label}>{t('Ladění')}</div>
                <TuningPanel tuning={tuning} />
              </div>
            )}

            {vectorData && (
              <div style={S.section}>
                <div style={S.label}>{t('Vrstvy')}</div>
                <LayerSelector
                  vectorData={vectorData}
                  extraCodes={extraCodes}
                  selectedCodes={selectedCodes}
                  onChange={onSelectedChange}
                  symbolColors={symbolColors}
                  showBulk
                />
                <div style={S.hint}>
                  {mode === 'png'
                    ? t('PNG ukazuje vyrenderovaný stav. Změny vrstev se do něj promítnou po „Vyrenderovat PNG“.')
                    : t('Vektorový náhled je zjednodušený — plný znakový klíč je v PNG.')}
                </div>
              </div>
            )}

            <div style={S.section}>
              <div style={S.label}>Export</div>
              {tuning.dirty && (
                <div style={{ ...S.hint, marginTop: 0, marginBottom: 8 }}>
                  {t('PNG a GPKG mají zatím předchozí nastavení. Nové do nich dostanete tlačítkem „Přepočítat PNG a GPKG“.')}
                </div>
              )}
              {hasFilter && (
                <button className="tap" style={{ ...S.btn, ...S.btnPrimary, opacity: renderBlocked ? 0.6 : 1 }}
                  onClick={handleRender} disabled={renderBlocked}>
                  {exporting ? `⏳ ${t('Renderuji výběr…')}` : `⚙ ${t('Vyrenderovat PNG s vybranými vrstvami')}`}
                </button>
              )}
              <a className="tap" style={{ ...S.btn, ...(hasFilter ? {} : S.btnPrimary) }} href={pngZipUrl} download="OMap.zip"
                onClick={handleDownload(pngZipUrl, 'OMap.zip')}
                title={t('ZIP s mapou, world file a souřadnicovým systémem. Po rozbalení ji QGIS i další GIS rovnou umístí na správné místo.')}>
                {dlBusy === 'OMap.zip' ? `⏳ ${t('Stahuji…')}` : `↓ ${t('Stáhnout PNG s world file')}`}
              </a>
              {hasFilter && selectedCodes.size === 0 ? (
                <span style={{ ...S.btn, opacity: 0.4, cursor: 'not-allowed' }}
                  title={t('Není zapnutá žádná vrstva')}>
                  ↓ {t('Exportovat GPKG pro OOM')}
                </span>
              ) : (
                <a className="tap" style={S.btn} href={gpkgUrl} download="OMap.gpkg"
                  onClick={handleDownload(gpkgUrl, 'OMap.gpkg')}
                  title={hasFilter ? t('Exportují se jen zapnuté vrstvy') : undefined}>
                  {dlBusy === 'OMap.gpkg' ? `⏳ ${t('Připravuji GPKG…')}` : `↓ ${t('Exportovat GPKG pro OOM')}${hasFilter ? ` (${t('výběr')})` : ''}`}
                </a>
              )}
              {dlError && (
                <div style={{ fontSize: 11, color: '#c0392b', marginTop: 4 }}>{dlError}</div>
              )}
            </div>
           </div>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}

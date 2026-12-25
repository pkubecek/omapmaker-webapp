import React, { useEffect, useRef, useState } from 'react';
import { getPngUrl, getPngZipUrl, getPreviewUrl, getGpkgUrl, getVectorsUrl, getColorsUrl, renderCustomPng, downloadFile } from '../api';
import ResultViewer from './ResultViewer';
import { t as tr, tServer, useT } from '../i18n';

const S = {
  panel: {
    width: 288,
    flexShrink: 0,
    background: 'var(--panel-bg)',
    borderLeft: '0.5px solid var(--panel-border)',
    overflowY: 'auto',
    display: 'flex',
    flexDirection: 'column',
  },
  section: {
    padding: '14px 16px',
    borderBottom: '0.5px solid var(--panel-border)',
  },
  sectionLabel: {
    fontFamily: 'var(--mono)',
    fontSize: 10,
    fontWeight: 500,
    letterSpacing: '0.08em',
    textTransform: 'uppercase',
    color: 'var(--text-secondary)',
    marginBottom: 10,
  },
  progressHeader: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 8,
  },
  progressTitle: { fontSize: 12, fontWeight: 500 },
  progressPct: { fontFamily: 'var(--mono)', fontSize: 11, color: 'var(--text-secondary)' },
  progressPctGroup: { display: 'flex', alignItems: 'baseline', gap: 6 },
  progressEta: { fontFamily: 'var(--mono)', fontSize: 10, transition: 'color 0.5s ease' },
  barRow: {
    display: 'flex',
    alignItems: 'center',
    gap: 8,
    marginBottom: 6,
  },
  barWrap: {
    flex: 1,
    background: 'var(--paper-dark)',
    borderRadius: 3,
    height: 4,
    overflow: 'hidden',
  },
  barFill: {
    height: '100%',
    borderRadius: 3,
    background: 'var(--brand-gradient)',
    transition: 'width 0.5s ease',
  },
  barFillError: { background: '#c96a3a' },
  cancelBtn: {
    flexShrink: 0,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    width: 18,
    height: 18,
    padding: 0,
    borderRadius: '50%',
    border: '0.5px solid var(--panel-border)',
    background: 'none',
    color: 'var(--text-secondary)',
    fontSize: 11,
    lineHeight: 1,
    cursor: 'pointer',
    transition: 'background 0.15s, color 0.15s, border-color 0.15s',
  },
  cancelBtnHover: {
    background: '#c96a3a',
    color: '#fff',
    borderColor: '#c96a3a',
  },
  stepText: {
    fontFamily: 'var(--mono)',
    fontSize: 11,
    color: 'var(--text-secondary)',
  },
  warning: {
    marginTop: 8, padding: '7px 9px',
    borderRadius: 'var(--radius-md)', border: '0.5px solid #c96a3a',
    color: '#c96a3a', fontSize: 11, lineHeight: 1.4,
  },
  logWrap: {
    fontFamily: 'var(--mono)',
    fontSize: 10,
    lineHeight: 1.8,
    maxHeight: 220,
    overflowY: 'auto',
    color: 'var(--text-secondary)',
  },
  logLine: { display: 'flex', gap: 6, alignItems: 'baseline' },
  logTime: { color: 'var(--text-muted)', flexShrink: 0, fontSize: 9 },
  logOk: { color: 'var(--forest)' },
  logWarn: { color: 'var(--rock)' },
  logInfo: { color: 'var(--text-secondary)' },
  outputSection: { padding: '14px 16px', flex: 1 },
  previewWrap: {
    borderRadius: 'var(--radius-md)',
    overflow: 'hidden',
    border: '0.5px solid var(--panel-border)',
    marginBottom: 10,
    aspectRatio: '1.414',
    background: 'var(--paper)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    position: 'relative',
    maxWidth: 420,
    marginLeft: 'auto',
    marginRight: 'auto',
  },
  previewImg: { width: '100%', height: '100%', objectFit: 'cover', display: 'block' },
  previewPlaceholder: { textAlign: 'center', color: 'var(--text-muted)', padding: 16 },
  placeholderIcon: { fontSize: 28, marginBottom: 6, opacity: 0.3 },
  placeholderText: { fontSize: 11, lineHeight: 1.4 },
  toggleRow: {
    display: 'flex', gap: 6, marginBottom: 10,
  },
  toggleBtn: {
    flex: 1, padding: '5px 0', fontSize: 10, fontFamily: 'var(--mono)',
    border: '0.5px solid var(--panel-border)', borderRadius: 'var(--radius-sm)',
    background: 'none', color: 'var(--text-secondary)', cursor: 'pointer',
  },
  toggleBtnActive: { background: 'var(--accent-soft)', color: 'var(--accent-strong)' },
  dlBtn: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    width: '100%',
    padding: '8px 0',
    borderRadius: 'var(--radius-md)',
    fontSize: 12,
    cursor: 'pointer',
    marginBottom: 6,
    border: '0.5px solid var(--panel-border)',
    background: 'none',
    color: 'var(--text-primary)',
    fontFamily: 'var(--sans)',
    transition: 'background 0.15s',
  },
  dlBtnPrimary: {
    background: 'var(--ink)',
    color: '#fff',
    borderColor: 'var(--ink)',
  },
  dlBtnDisabled: { opacity: 0.38, cursor: 'not-allowed' },
};

// Tlačítko Generovat mapu
function RunBtn({ disabled, onClick, children }) {
  const [hovered, setHovered] = useState(false);
  return (
    <button className="tap"
      onClick={onClick}
      disabled={disabled}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{
        width: '100%', padding: '9px 0',
        borderRadius: 'var(--radius-md)', border: 'none',
        background: disabled ? 'var(--panel-border)' : hovered ? 'var(--brand-gradient-hover)' : 'var(--brand-gradient)',
        color: disabled ? 'var(--text-muted)' : '#fff',
        fontSize: 12, fontFamily: 'var(--sans)', fontWeight: 600,
        cursor: disabled ? 'not-allowed' : 'pointer',
        transition: 'background 0.15s',
        letterSpacing: '0.02em',
      }}
    >
      {children}
    </button>
  );
}

// Tlačítko se stažením + hover efekt
function DlBtn({ title, href, download, disabled, primary, onClick, children }) {
  const [hovered, setHovered] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const baseStyle = {
    display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6,
    width: '100%', padding: '8px 0', borderRadius: 'var(--radius-md)',
    fontSize: 12, cursor: disabled ? 'not-allowed' : 'pointer',
    marginBottom: 6, fontFamily: 'var(--sans)', textDecoration: 'none',
    border: '0.5px solid var(--panel-border)',
    transition: 'background 0.15s, border-color 0.15s, opacity 0.15s',
    opacity: disabled ? 0.38 : 1,
    ...(primary ? {
      background: hovered && !disabled ? 'var(--ink-light)' : 'var(--ink)',
      color: '#fff',
      borderColor: 'var(--ink)',
    } : {
      background: hovered && !disabled ? 'var(--surface-hover)' : 'none',
      color: 'var(--text-primary)',
    }),
  };

  if (disabled) {
    return <button className="tap" style={baseStyle} disabled>{children}</button>;
  }

  if (onClick) {
    return (
      <button className="tap"
        onClick={onClick}
        style={baseStyle}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
      >
        {children}
      </button>
    );
  }

  // Stahuje se přes fetch (downloadFile), ne navigací — chyba backendu tak
  // neodvede stránku pryč a nesmaže job (viz api.js).
  const handleDownload = async (e) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await downloadFile(href, download);
    } catch (err) {
      console.error('Stažení selhalo', err);
      setError(tServer(err.message) || tr('Stažení selhalo'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <a className="tap"
        href={href}
        download={download}
        onClick={handleDownload}
        style={{ ...baseStyle, opacity: busy ? 0.6 : baseStyle.opacity }}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
      >
        {busy ? `⏳ ${tr('Stahuji…')}` : children}
      </a>
      {error && (
        <div style={{ fontSize: 11, color: 'var(--danger, #c0392b)', margin: '-2px 0 6px' }}>
          {error}
        </div>
      )}
    </>
  );
}

const STATUS_LABELS = {
  idle: 'Čeká na spuštění',
  queued: 'Ve frontě...',
  running: 'Zpracovávám...',
  done: 'Hotovo ✓',
  error: 'Chyba!',
  cancelled: 'Zrušeno',
};

// Odhad zbývajícího času z uplynulého času a aktuálního progressu.
// Lineární extrapolace: při 20 % hotovo za 2 min odhadneme dalších 8 min.
function formatEta(seconds) {
  if (seconds == null || !isFinite(seconds) || seconds < 0) return null;
  const s = Math.round(seconds);
  if (s <= 0) return tr('chvilku');
  if (s < 60) return `~${s} s`;
  const min = Math.floor(s / 60);
  const sec = s % 60;
  return sec === 0 ? `~${min} min` : `~${min} min ${sec} s`;
}

function useEtaSeconds(startedAt, progress, isRunning) {
  const [now, setNow] = useState(() => Date.now());
  // Kotva odhadu: zbývající čas spočtený v okamžiku poslední změny progressu.
  // Mezi změnami se od ní jen odečítá uplynulý čas → ETA odpočítává dolů.
  const anchor = useRef(null); // { progress, remaining, at }

  useEffect(() => {
    if (!isRunning) return undefined;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [isRunning]);

  if (!isRunning || !startedAt || !progress || progress <= 0) {
    anchor.current = null;
    return null;
  }

  const a = anchor.current;
  if (!a || a.progress !== progress) {
    const elapsedSec = Date.now() / 1000 - startedAt;
    if (elapsedSec <= 0) return null;
    let estimate = elapsedSec * (100 - progress) / progress;
    // Vyhlazení: nový odhad zprůměruj s tím, co zrovna odpočítáváme (méně skáče)
    if (a) {
      const counting = a.remaining - (Date.now() - a.at) / 1000;
      if (counting > 0) estimate = (estimate + counting) / 2;
    }
    anchor.current = { progress, remaining: estimate, at: Date.now() };
  }

  const t = Math.max(now, anchor.current.at);
  const remainingSec = anchor.current.remaining - (t - anchor.current.at) / 1000;
  return Math.max(remainingSec, 0);
}

// Barva podle toho, jak blízko je odhadovaný konec zpracování —
// tou se obarví přímo existující progress bar (žádný nový element).
function etaColor(remainingSec) {
  if (remainingSec == null) return null;
  if (remainingSec > 300) return 'var(--forest)';
  if (remainingSec > 60) return 'var(--forest)';
  return 'var(--forest)';
}

// Kolečko se křížkem vedle progress baru — zruší běžící/frontou čekající job
function CancelBtn({ onClick }) {
  const [hovered, setHovered] = useState(false);
  return (
    <button className="tap-area"
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      title={tr('Zrušit job')}
      style={{ ...S.cancelBtn, ...(hovered ? S.cancelBtnHover : {}) }}
    >
      ✕
    </button>
  );
}

// Po přepočtu mají soubory stejnou adresu → číslo verze, ať je prohlížeč nevezme z paměti
const versioned = (url, rev) => (rev ? `${url}${url.includes('?') ? '&' : '?'}v=${rev}` : url);

export default function OutputPanel({ job, logLines, canRun, running, onRun, onCancel, onReportError, tuning, fill }) {
  const t = useT();
  const logRef = useRef(null);
  const [viewerOpen, setViewerOpen] = useState(false);
  const autoOpenedFor = useRef(null); // jobId, pro který se okno už automaticky otevřelo
  const [vectorData, setVectorData] = useState(null);
  const [vectorsLoading, setVectorsLoading] = useState(false);
  const [symbolColors, setSymbolColors] = useState(null);
  const [selectedCodes, setSelectedCodes] = useState(null); // null = vše
  const [exporting, setExporting] = useState(false);
  const [customPngUrl, setCustomPngUrl] = useState(null);
  const { status = 'idle', progress = 0, step = '', jobId = null, started_at: startedAt = null, queuePosition = null, warnings = [], scale = null } = job || {};
  const isQueued = status === 'queued';
  const isDone = status === 'done';
  const isError = status === 'error';
  const isCancelled = status === 'cancelled';
  const etaSeconds = useEtaSeconds(startedAt, progress, status === 'running');

  // Auto-scroll log
  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logLines]);

  // Po dokončení jobu automaticky otevři okno s výsledkem (jednou pro každý job)
  useEffect(() => {
    if (isDone && jobId && autoOpenedFor.current !== jobId) {
      autoOpenedFor.current = jobId;
      setViewerOpen(true);
    }
    if (!isDone) setViewerOpen(false);
  }, [isDone, jobId]);

  // Přepočet s novým nastavením přepsal soubory, vlastní výběr vrstev je zastaralý
  const { rev } = tuning;
  useEffect(() => { setCustomPngUrl(null); }, [rev]);

  // Stáhni vektorová data pro live náhled, jakmile je job hotový
  useEffect(() => {
    if (!isDone || !jobId) { setVectorData(null); setSymbolColors(null); return; }
    setSelectedCodes(null);
    setCustomPngUrl(null);
    setVectorsLoading(true);
    fetch(getVectorsUrl(jobId))
      .then((r) => (r.ok ? r.json() : null))
      .then(setVectorData)
      .catch(() => setVectorData(null))
      .finally(() => setVectorsLoading(false));
    fetch(getColorsUrl(jobId))
      .then((r) => (r.ok ? r.json() : null))
      .then(setSymbolColors)
      .catch(() => setSymbolColors(null));
  }, [isDone, jobId]);

  const panelStyle = {
    ...S.panel,
    width: fill ? '100%' : 'clamp(240px, 20vw, 320px)',
  };

  const handleExportCustomPng = async () => {
    if (!jobId) return;
    setExporting(true);
    try {
      const codesArray = selectedCodes === null ? null : Array.from(selectedCodes);
      const { png_url } = await renderCustomPng(jobId, codesArray);
      setCustomPngUrl(png_url);
    } catch (err) {
      console.error('Export s vlastním výběrem selhal', err);
    } finally {
      setExporting(false);
    }
  };

  const currentPngUrl = customPngUrl || (jobId ? versioned(getPngUrl(jobId), rev) : undefined);
  const pngZipUrl = jobId ? versioned(getPngZipUrl(jobId, !!customPngUrl), rev) : undefined;
  const currentGpkgUrl = jobId ? versioned(getGpkgUrl(jobId, selectedCodes), rev) : undefined;
  // GPKG se exportuje jen s vrstvami zakliknutými ve výběru (null = vše)
  const noLayersSelected = selectedCodes !== null && selectedCodes.size === 0;

  return (
    <div style={panelStyle}>
      {/* Generovat mapu */}
      <div data-tour="run" style={{ padding: '12px 16px', borderBottom: '0.5px solid var(--panel-border)' }}>
        <RunBtn disabled={!canRun || running} onClick={onRun}>
          {isQueued ? `⏳ ${t('Čekám ve frontě...')}` : running ? `⏳ ${t('Zpracovávám...')}` : `▶ ${t('Generovat mapu')}`}
        </RunBtn>
        {!canRun && !running && (
          <div style={{ fontSize: 10, color: 'var(--text-muted)', fontFamily: 'var(--mono)', marginTop: 5, textAlign: 'center' }}>
            {t('Nahrajte DMR a DMP')}
          </div>
        )}
      </div>

      {/* Progress */}
      <div style={S.section}>
        <div style={S.sectionLabel}>{t('Průběh zpracování')}</div>
        <div style={S.progressHeader}>
          <span style={S.progressTitle}>
            {isQueued && queuePosition ? t('Ve frontě — {n}. v pořadí', { n: queuePosition }) : (STATUS_LABELS[status] ? t(STATUS_LABELS[status]) : status)}
          </span>
          <span style={S.progressPctGroup}>
            {etaSeconds != null && (
              <span style={{ ...S.progressEta, color: etaColor(etaSeconds) }}>
                {t('zbývá {eta}', { eta: formatEta(etaSeconds) })}
              </span>
            )}
            <span style={S.progressPct}>{status === 'idle' ? '—' : `${Math.round(progress)}%`}</span>
          </span>
        </div>
        <div style={S.barRow}>
          <div style={S.barWrap}>
            <div
              style={{
                ...S.barFill,
                ...(isError || isCancelled
                  ? S.barFillError
                  : etaColor(etaSeconds) ? { background: etaColor(etaSeconds) } : {}),
                width: `${progress}%`,
              }}
            />
          </div>
          {running && onCancel && <CancelBtn onClick={onCancel} />}
        </div>
        <div style={S.stepText}>
          {status === 'idle'
            ? t('Nahrajte DMR a DMP, pak klikněte Generovat mapu')
            : tServer(step) || '—'}
        </div>
        {isDone && warnings.map((w) => (
          <div key={w} role="status" style={S.warning}>⚠ {t(w)}</div>
        ))}
        {isError && onReportError && (
          <button
            onClick={onReportError}
            style={{
              marginTop: 10, width: '100%', padding: '7px 0',
              borderRadius: 'var(--radius-md)', border: '0.5px solid #c96a3a',
              background: 'none', color: '#c96a3a', cursor: 'pointer',
              fontSize: 12, fontFamily: 'var(--sans)', fontWeight: 600,
            }}
          >
            ⚠ {t('Nahlásit chybu')}
          </button>
        )}
      </div>

      {/* Log */}
      <div style={S.section}>
        <div style={S.sectionLabel}>{t('Log')}</div>
        <div style={S.logWrap} ref={logRef}>
          {logLines.length === 0 && (
            <span style={{ color: 'var(--text-muted)', fontSize: 10 }}>{t('Zde se zobrazí průběh...')}</span>
          )}
          {logLines.map((line, i) => (
            <div style={S.logLine} key={i}>
              <span style={S.logTime}>{line.time}</span>
              <span style={line.type === 'ok' ? S.logOk : line.type === 'warn' ? S.logWarn : S.logInfo}>
                {line.msg}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* Output */}
      <div data-tour="output" style={S.outputSection}>
        <div style={S.sectionLabel}>{t('Výstup')}</div>

        <div
          style={{ ...S.previewWrap, cursor: isDone && jobId ? 'zoom-in' : 'default' }}
          onClick={() => isDone && jobId && setViewerOpen(true)}
          title={isDone && jobId ? t('Otevřít výslednou mapu s vrstvami') : undefined}
        >
          {isDone && jobId ? (
            <>
              <img
                style={S.previewImg}
                src={customPngUrl || versioned(getPreviewUrl(jobId), rev)}
                alt={t('Náhled vygenerované mapy')}
                onError={(e) => { e.target.style.display = 'none'; }}
              />
              <div style={{
                position: 'absolute', bottom: 6, right: 6,
                background: 'rgba(0,0,0,0.45)', borderRadius: 4,
                padding: '2px 5px', fontSize: 11, color: '#fff', pointerEvents: 'none',
              }}>⛶</div>
            </>
          ) : (
            <div style={S.previewPlaceholder}>
              <div style={S.placeholderIcon}>🗺</div>
              <div style={S.placeholderText}>
                {isError ? t('Zpracování selhalo') : isCancelled ? t('Job byl zrušen') : t('Výsledná mapa se zobrazí zde')}
              </div>
            </div>
          )}
        </div>

        {isDone && jobId && (
          <DlBtn onClick={() => setViewerOpen(true)} primary>
            🗺 {t('Otevřít mapu a vrstvy')}
          </DlBtn>
        )}

        {viewerOpen && isDone && jobId && (
          <ResultViewer
            onClose={() => setViewerOpen(false)}
            vectorData={tuning.vectors || vectorData}
            vectorsLoading={vectorsLoading}
            symbolColors={symbolColors}
            selectedCodes={selectedCodes}
            onSelectedChange={setSelectedCodes}
            pngUrl={currentPngUrl}
            pngZipUrl={pngZipUrl}
            gpkgUrl={currentGpkgUrl}
            onRenderCustom={handleExportCustomPng}
            exporting={exporting}
            tuning={tuning}
            scale={scale}
          />
        )}

        {tuning.dirty && (
          <div style={S.warning}>{t('PNG a GPKG mají zatím předchozí nastavení. Nové do nich dostanete tlačítkem „Přepočítat PNG a GPKG“.')}</div>
        )}

        <DlBtn href={isDone && jobId ? pngZipUrl : undefined}
          title={t('ZIP s mapou, world file a souřadnicovým systémem. Po rozbalení ji QGIS i další GIS rovnou umístí na správné místo.')}
          download="OMap.zip" disabled={!isDone}>
          ↓ {t('Stáhnout PNG s world file')}
        </DlBtn>

        <DlBtn href={isDone && jobId && !noLayersSelected ? currentGpkgUrl : undefined}
          download="OMap.gpkg" disabled={!isDone || noLayersSelected}>
          ↓ {t('Exportovat GPKG pro OpenOrienteeringMapper')}
        </DlBtn>

        <DlBtn href={`${process.env.REACT_APP_API_URL || 'http://localhost:8000'}/api/crt/OMapMaker-OpenOrienteeringMapper_10_000.crt`}
          download="OMapMaker-OpenOrienteeringMapper_10_000.crt">
          ↓ {t('Stáhnout CRT pro ISOM 2017-2')}
        </DlBtn>

        <DlBtn href={`${process.env.REACT_APP_API_URL || 'http://localhost:8000'}/api/crt/OMapMaker-OpenOrienteeringMapper_4_000.crt`}
          download="OMapMaker-OpenOrienteeringMapper_4_000.crt">
          ↓ {t('Stáhnout CRT pro ISSprOM 2019-2')}
        </DlBtn>
      </div>
    </div>
  );
}
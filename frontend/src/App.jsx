import React, { useState, useCallback, useRef, useEffect } from 'react';
import Topbar from './components/Topbar';
import SettingsPanel from './components/SettingsPanel';
import MapView from './components/MapView';
import OutputPanel from './components/OutputPanel';
import CuzkDownloader from './components/CuzkDownloader';
import HelpModal from './components/HelpModal';
import Tour, { TOUR_SEEN_KEY } from './components/Tour';
import WhatsNewModal, { whatsNewSeen, markWhatsNewSeen } from './components/WhatsNewModal';
import Layout from './components/Layout';
import { useBreakpoint } from './hooks/useBreakpoint';
import { startJob, getJobStatus, cancelJob, heartbeatJob, releaseJob } from './api';
import FeedbackModal from './components/FeedbackModal';
import useTuning from './tuning/useTuning';
import { t, tServer, useT } from './i18n';
import { APP_VERSION } from './components/WhatsNewModal';

const DEFAULT_SETTINGS = {
  scale: '10000',
  paper: 'A4 na šířku',
  contourInterval: '5',
  sigma: '4',
  slopeThreshold: '45',
  bin1: '1',
  bin2: '2',
  bin3: '8',
  bin4: '14',
  // Prohlubně
  depMinDiameter: '2',
  depMaxDiameter: '10',
  depMinDepth: '0.5',
  // Kupky
  knoMinDiameter: '1.5',
  knoMaxDiameter: '10',
  knoMinHeight: '0.5',
  layers: {
    contours: true,
    rocks: true,
    water: true,
    vegetation: true,
    roads: true,
    buildings: true,
    man_made: true,
    magnetic_lines: false,
  },
  download_zabaged: false,
  ortho_surface: false,
};

const DEFAULT_FILES = {
  dtm: null,
  dsm: null,
  zabaged: [],
  isom: [],
};

const PAPER_MAP = {
  'A4 na šířku': 'A4 (Landscape)',
  'A4 na výšku': 'A4 (Portrait)',
  'A3 na šířku': 'A3 (Landscape)',
  'A3 na výšku': 'A3 (Portrait)',
  'Extent dat': 'Data Extent',
};

function nowStr() {
  const d = new Date();
  return [d.getHours(), d.getMinutes(), d.getSeconds()]
    .map((n) => String(n).padStart(2, '0'))
    .join(':');
}

export default function App() {
  useT(); // překreslit při změně jazyka (texty níže volají t())
  const [settings, setSettings] = useState(DEFAULT_SETTINGS);
  const [files, setFiles] = useState(DEFAULT_FILES);
  const [bbox, setBbox] = useState(null);
  const [job, setJob] = useState({ status: 'idle', progress: 0, step: '', jobId: null });
  const [logLines, setLogLines] = useState([]);
  const [showHelp, setShowHelp] = useState(
    () => localStorage.getItem('omapmaker_help_seen') !== '1'
  );
  // Průvodce rozhraním — jednou po první návštěvě (po zavření nápovědy)
  const [showTour, setShowTour] = useState(false);
  const tourSeen = () => { try { return localStorage.getItem(TOUR_SEEN_KEY) === '1'; } catch { return true; } };
  // Novinky verze — jednou každému, kdo aplikaci už zná (prošel průvodcem).
  // Nováček dostane nápovědu + průvodce a novinky by pro něj byly šum.
  const [showWhatsNew, setShowWhatsNew] = useState(() => {
    if (whatsNewSeen()) return false;
    if (!tourSeen()) { markWhatsNewSeen(); return false; }
    return true;
  });
  useEffect(() => {
    if (!showHelp && !tourSeen()) setShowTour(true); // nápověda se nezobrazila → rovnou průvodce
  }, []);
  const handleHelpClose = (startTour = false) => {
    setShowHelp(false);
    if (startTour || !tourSeen()) setShowTour(true);
  };
  const pollRef = useRef(null);
  const lastStepRef = useRef(null);

  // Výsledek na serveru žije jen dokud je otevřený: heartbeat každou minutu,
  // při odchodu ze stránky ho rovnou uvolníme (backend smaže data hned).
  const jobIdRef = useRef(null);
  useEffect(() => { jobIdRef.current = job.jobId; }, [job.jobId]);
  useEffect(() => {
    if (job.status !== 'done' || !job.jobId) return undefined;
    const id = job.jobId;
    const timer = setInterval(() => {
      heartbeatJob(id).catch((err) => {
        if (err.response?.status === 404) {
          clearInterval(timer);
          setLogLines((prev) => [...prev.slice(-199), {
            time: nowStr(), type: 'warn',
            msg: t('Výsledek už byl ze serveru smazán — pro nové stažení spusť generování znovu.'),
          }]);
        }
      });
    }, 60000);
    return () => clearInterval(timer);
  }, [job.status, job.jobId]);
  useEffect(() => {
    const onLeave = () => releaseJob(jobIdRef.current);
    window.addEventListener('pagehide', onLeave);
    return () => window.removeEventListener('pagehide', onLeave);
  }, []);

  const addLog = useCallback((msg, type = 'info') => {
    setLogLines((prev) => [...prev.slice(-199), { time: nowStr(), msg, type }]);
  }, []);

  const stopPolling = () => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
  };

  const pollJob = useCallback((jobId) => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      try {
        const data = await getJobStatus(jobId);
        setJob((prev) => ({
          ...prev,
          status: data.status,
          progress: data.progress ?? prev.progress,
          step: data.step ?? prev.step,
          started_at: data.started_at ?? prev.started_at,
          warnings: data.warnings || [],
          scale: data.scale ?? null,
          queuePosition: data.status === 'queued' ? (data.queue_position ?? null) : null,
          jobId,
        }));
        // Log jen při změně kroku — ve frontě se stav opakuje každých 1,5 s
        if (data.step && data.step !== lastStepRef.current) {
          lastStepRef.current = data.step;
          addLog(tServer(data.step), data.status === 'error' ? 'warn' : 'info');
        }
        if (data.status === 'done' || data.status === 'error' || data.status === 'cancelled') {
          stopPolling();
          if (data.status === 'done') {
            (data.warnings || []).forEach((w) => addLog(t(w), 'warn'));
            addLog(t('Analýza dokončena.'), 'ok');
          }
          else if (data.status === 'cancelled') addLog(t('Job zrušen.'), 'warn');
          else {
            setJob((prev) => ({ ...prev, error: data.error || null }));
            addLog(t('Chyba: {msg}', { msg: data.error || t('Neznámá chyba') }), 'warn');
          }
        }
      } catch (err) {
        addLog(t('Chyba při komunikaci se serverem.'), 'warn');
      }
    }, 1500);
  }, [addLog]);

  const handleRun = useCallback(async () => {
    if (!files.dtm) return;
    // Předchozí výsledek už nikdo nepotřebuje → smazat na serveru hned
    if (jobIdRef.current) releaseJob(jobIdRef.current);
    setLogLines([]);
    lastStepRef.current = null;
    setJob({ status: 'queued', progress: 0, step: t('Odesílám data...'), jobId: null });
    addLog(t('Spouštím analýzu...'), 'info');

    const formData = new FormData();

    // Pokud soubory jsou na serveru (z ČÚZK/GUGiK downloadu), pošli jen cesty
    if (files.dtm?.serverPath) {
      formData.append('dtm_server_path', files.dtm.serverPath);
    } else {
      formData.append('dtm', files.dtm);
    }
    if (files.dsm?.serverPath) {
      formData.append('dsm_server_path', files.dsm.serverPath);
    } else if (files.dsm) {
      formData.append('dsm', files.dsm);
    }
    // Posílej jen .shp soubory jako 'zabaged' — backend je zpracuje přes gpd.read_file()
    // Sidecar soubory (.dbf, .shx, .prj) pošli zvlášť — backend je uloží do stejné složky
    (files.zabaged || []).forEach((f) => {
      if (f.name.toLowerCase().endsWith('.shp')) {
        formData.append('zabaged', f);
      } else {
        formData.append('zabaged_sidecar', f);
      }
    });
    (files.isom || []).forEach((f) => {
      if (f.name.toLowerCase().endsWith('.shp')) {
        formData.append('isom', f);
      } else {
        formData.append('isom_sidecar', f);
      }
    });

    // CRS i odklon mag. poledníků určuje backend z dat (hlavička LAZ + poloha)
    const params = {
      scale: parseInt(settings.scale),
      paper_format: PAPER_MAP[settings.paper] || settings.paper,
      contour_interval: parseFloat(settings.contourInterval),
      sigma: parseFloat(settings.sigma),
      slope_threshold: parseFloat(settings.slopeThreshold),
      bins: [
        parseFloat(settings.bin1),
        parseFloat(settings.bin2),
        parseFloat(settings.bin3),
        parseFloat(settings.bin4),
      ],
      depressions: {
        min_diameter: parseFloat(settings.depMinDiameter),
        max_diameter: parseFloat(settings.depMaxDiameter),
        min_depth: parseFloat(settings.depMinDepth),
      },
      knolls: {
        min_diameter: parseFloat(settings.knoMinDiameter),
        max_diameter: parseFloat(settings.knoMaxDiameter),
        min_height: parseFloat(settings.knoMinHeight),
      },
      layers: settings.layers,
      download_zabaged: !!settings.download_zabaged,
      ortho_surface: String(settings.scale) === '4000' && !!settings.ortho_surface,
      bbox: bbox || null,
    };

    try {
      const { job_id } = await startJob(formData, params);
      addLog(t('Job spuštěn: {id}', { id: job_id }), 'ok');
      setJob((prev) => ({ ...prev, status: 'running', jobId: job_id }));
      pollJob(job_id);
    } catch (err) {
      const msg = err.response?.data?.detail || err.message;
      addLog(t('Chyba při spuštění: {msg}', { msg }), 'warn');
      setJob({ status: 'error', progress: 0, step: msg, jobId: null });
    }
  }, [files, settings, bbox, addLog, pollJob]);

  const handleCancel = useCallback(async () => {
    if (!job.jobId) return;
    addLog(t('Ruším job...'), 'info');
    try {
      const data = await cancelJob(job.jobId);
      stopPolling();
      setJob((prev) => ({ ...prev, status: data.status || 'cancelled', step: data.step || t('Zrušeno uživatelem.') }));
      addLog(t('Job zrušen.'), 'warn');
    } catch (err) {
      const msg = err.response?.data?.detail || err.message;
      addLog(t('Zrušení se nezdařilo: {msg}', { msg }), 'warn');
    }
  }, [job.jobId, addLog]);

  const handleCuzkComplete = useCallback((dmrPath, dmpPath, crs, mode) => {
    if (mode === 'server_path') {
      // Serverové cesty — nepotřebujeme File objekty
      addLog(t('DTM načteno: {name}', { name: dmrPath.split('/').pop() }), 'ok');
      if (dmpPath) addLog(t('DSM načteno: {name}', { name: dmpPath.split('/').pop() }), 'ok');
      else addLog(t('DSM nedostupný (pipeline použije jen DTM)'), 'warn');
      // Bez DSM nové oblasti nesmí zůstat DSM z předchozího stahování (jiná oblast)
      setFiles(prev => ({ ...prev, dtm: { serverPath: dmrPath, name: dmrPath.split('/').pop() }, dsm: dmpPath ? { serverPath: dmpPath, name: dmpPath.split('/').pop() } : null }));
    } else {
      // Fallback: File objekty (ruční upload)
      addLog(t('DTM načteno: {name}', { name: `${dmrPath.name} (${(dmrPath.size / 1e6).toFixed(1)} MB)` }), 'ok');
      if (dmpPath) addLog(t('DSM načteno: {name}', { name: `${dmpPath.name} (${(dmpPath.size / 1e6).toFixed(1)} MB)` }), 'ok');
      else addLog(t('DSM nedostupný (pipeline použije jen DTM)'), 'warn');
      setFiles(prev => ({ ...prev, dtm: dmrPath, dsm: dmpPath || prev.dsm }));
    }
    // CRS výstupu se bere z dat (backend čte hlavičku LAZ) — jen informace
    if (crs) addLog(t('Souřadnicový systém dat: {crs}', { crs }), 'info');
  }, [addLog]);

  const canRun = Boolean(files.dtm);
  const hasDtm = Boolean(files.dtm?.serverPath || (files.dtm && files.dtm.size > 0));
  const hasDsm = Boolean(files.dsm?.serverPath || (files.dsm && files.dsm.size > 0));
  const running = job.status === 'running' || job.status === 'queued';

  let topStatus;
  if (!hasDtm && !hasDsm) topStatus = t('Nahrajte DTM a DSM');
  else if (!hasDtm) topStatus = t('Chybí DTM');
  else if (!hasDsm) topStatus = t('Připraveno (bez DSM — bez vegetace)');
  else if (job.status === 'queued') topStatus = job.queuePosition ? t('Ve frontě — {n}. v pořadí', { n: job.queuePosition }) : t('Ve frontě...');
  else if (running) topStatus = t('Zpracovávám...');
  else if (job.status === 'done') topStatus = t('Mapa vygenerována ✓');
  else if (job.status === 'error') topStatus = t('Chyba!');
  else if (job.status === 'cancelled') topStatus = t('Zrušeno');
  else topStatus = t('Připraveno ke spuštění');

  // Hlášení chyb / zpětná vazba (formulář → GitHub issue)
  const [feedback, setFeedback] = useState(null); // null = zavřeno, jinak { kind, context }
  const openFeedback = useCallback((opts = {}) => setFeedback({ kind: opts.kind || 'bug', context: opts.context || null }), []);
  const reportJobError = useCallback(() => {
    openFeedback({
      kind: 'job_error',
      context: {
        job_id: job.jobId || undefined,
        error: job.error || job.step || undefined,
        log: logLines.map((l) => `[${l.time}] ${l.msg}`),
        bbox: bbox || undefined,
      },
    });
  }, [openFeedback, job, logLines, bbox]);

  const { mode, landscape } = useBreakpoint();
  const [pane, setPane] = useState('map');   // viditelný panel na telefonu a tabletu
  const fill = mode !== 'desktop';           // panel vyplní místo, které mu dá Layout
  const tuning = useTuning(job.status === 'done' ? job.jobId : null);

  const settingsPane = (
    <SettingsPanel
      settings={settings}
      onSettings={setSettings}
      files={files}
      onFiles={setFiles}
      fill={fill}
    />
  );

  const mapPane = (
    <MapView
      bbox={bbox}
      onBboxChange={setBbox}
      onCuzkComplete={handleCuzkComplete}
      onHelp={() => setShowHelp(true)}
      onReport={openFeedback}
    />
  );

  const outputPane = (
    <OutputPanel
      job={job}
      logLines={logLines}
      canRun={canRun}
      running={running}
      onRun={handleRun}
      onCancel={handleCancel}
      onReportError={reportJobError}
      tuning={tuning}
      fill={fill}
    />
  );

  return (
    <div className="app-shell">
      <Topbar
        status={topStatus}
        isMobile={mode === 'phone'}
        onFeedback={() => openFeedback({ kind: 'bug' })}
        onShowNews={() => setShowWhatsNew('history')}
      />

      <div style={{ flex: 1, overflow: 'hidden', position: 'relative', minHeight: 0 }}>
        <Layout
          mode={mode}
          landscape={landscape}
          pane={pane}
          onPane={setPane}
          settingsPane={settingsPane}
          mapPane={mapPane}
          outputPane={outputPane}
        />
      </div>

      {showWhatsNew && (
        <WhatsNewModal history={showWhatsNew === 'history'} onClose={() => setShowWhatsNew(false)} />
      )}
      {showHelp && !showWhatsNew && <HelpModal onClose={handleHelpClose} />}
      {showTour && !showHelp && <Tour onFinish={() => setShowTour(false)} onPane={setPane} isMobile={mode === 'phone'} />}
      {feedback && (
        <FeedbackModal
          initialKind={feedback.kind}
          context={feedback.context}
          appVersion={APP_VERSION}
          onClose={() => setFeedback(null)}
        />
      )}
    </div>
  );
}
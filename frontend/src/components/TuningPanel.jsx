import React from 'react';
import { getLang, useT } from '../i18n';

const S = {
  group: { marginBottom: 14, breakInside: 'avoid' },
  groupTitle: { fontSize: 12, fontWeight: 600, marginBottom: 6, display: 'flex', alignItems: 'baseline', gap: 8 },
  busy: { fontSize: 10, fontWeight: 400, color: 'var(--text-muted)', fontFamily: 'var(--mono)' },
  row: { marginBottom: 6 },
  head: { display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 11, color: 'var(--text-secondary)' },
  value: { fontFamily: 'var(--mono)', color: 'var(--text-primary)', whiteSpace: 'nowrap' },
  range: { width: '100%', height: 22, margin: 0, accentColor: 'var(--accent)', cursor: 'pointer', touchAction: 'pan-y' },
  note: { fontSize: 11, color: 'var(--text-secondary)', lineHeight: 1.5, marginBottom: 8 },
  btn: {
    display: 'block', width: '100%', padding: '8px 0', marginBottom: 6, borderRadius: 'var(--radius-md)',
    fontSize: 12, fontFamily: 'var(--sans)', cursor: 'pointer',
    border: '0.5px solid var(--panel-border)', background: 'none', color: 'var(--text-primary)',
  },
  primary: { background: 'var(--brand-gradient)', color: '#fff', border: 'none', fontWeight: 600 },
  bar: { height: 4, borderRadius: 2, background: 'var(--panel-border)', overflow: 'hidden', marginBottom: 6 },
  error: { fontSize: 11, color: '#c0392b', lineHeight: 1.4, marginBottom: 8 },
};

// [nastavení, popisek, min, max, krok, jednotka]; bins.N = N-tá hranice výšky
const GROUPS = [
  ['contours', 'Vrstevnice', [
    ['contour_interval', 'Interval', 0.5, 20, 0.5, 'm'],
    ['sigma', 'Vyhlazení', 0, 12, 0.5, ''],
  ]],
  ['vegetation', 'Výška vegetace', [
    ['bins.0', 'Otevřený prostor (do)', 0.5, 30, 0.5, 'm'],
    ['bins.1', 'Boj (do)', 0.5, 30, 0.5, 'm'],
    ['bins.2', 'Chůze (do)', 0.5, 30, 0.5, 'm'],
    ['bins.3', 'Pomalý běh (do)', 0.5, 30, 0.5, 'm'],
  ]],
  ['rocks', 'Skály', [
    ['slope_threshold', 'Minimální sklon', 20, 80, 1, '°'],
  ]],
  ['forms', 'Kupky', [
    ['kno_min_height', 'Min. výška', 0.1, 3, 0.1, 'm'],
    ['kno_min_diameter', 'Min. průměr', 0.5, 12, 0.5, 'm'],
    ['kno_max_diameter', 'Max. průměr', 0.5, 12, 0.5, 'm'],
  ]],
  ['forms', 'Prohlubně', [
    ['dep_min_depth', 'Min. hloubka', 0.1, 3, 0.1, 'm'],
    ['dep_min_diameter', 'Min. průměr', 0.5, 12, 0.5, 'm'],
    ['dep_max_diameter', 'Max. průměr', 0.5, 20, 0.5, 'm'],
  ]],
];

const read = (params, name) => (name.startsWith('bins.') ? params.bins[+name.slice(5)] : params[name]);

/** Hranice výšek musí jít vzestupně → posunutá hranice s sebou vezme sousední. */
function patchFor(params, name, value) {
  if (!name.startsWith('bins.')) return { [name]: value };
  const at = +name.slice(5);
  return { bins: params.bins.map((b, i) => (i < at ? Math.min(b, value) : i > at ? Math.max(b, value) : value)) };
}

function Slider({ label, unit, value, min, max, step, onChange }) {
  const t = useT();
  const text = `${value.toLocaleString(getLang(), { maximumFractionDigits: 2 })}${unit === '°' ? '°' : unit && ` ${unit}`}`;
  return (
    <label style={{ ...S.row, display: 'block' }}>
      <span style={S.head}><span>{t(label)}</span><output style={S.value}>{text}</output></span>
      <input type="range" style={S.range} value={value} aria-valuetext={text}
        min={Math.min(min, value)} max={Math.max(max, value)} step={step}
        onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  );
}

export default function TuningPanel({ tuning }) {
  const t = useT();
  const { status, params, head, busy, dirty, apply, error } = tuning;

  if (status === 'unsupported') return <div style={S.note}>{t('Tenhle prohlížeč ladění nepodporuje. Zkuste novější verzi.')}</div>;
  if (status !== 'ready') {
    return (
      <>
        <div style={S.note}>{t('Měňte parametry a mapa se hned překreslí.')}</div>
        {status === 'error' && <div style={S.error}>{t('Podklady pro ladění se nepodařilo načíst.')}</div>}
        <button className="tap" style={{ ...S.btn, opacity: status === 'loading' ? 0.6 : 1 }} disabled={status === 'loading'} onClick={tuning.load}>
          {status === 'loading' ? t('Načítám podklady…') : t('Doladit mapu')}
        </button>
      </>
    );
  }
  const running = apply.status === 'running';
  return (
    <>
      {GROUPS.filter(([layer]) => layer !== 'vegetation' || head.vegetation).map(([layer, title, rows]) => (
        <div key={title} style={S.group}>
          <div style={S.groupTitle}>
            {t(title)}
            {busy[layer] && <span style={S.busy}>{t('počítám…')}</span>}
          </div>
          {rows.map(([name, label, min, max, step, unit]) => (
            <Slider key={name} label={label} unit={unit} min={min} max={max} step={step}
              value={read(params, name)} onChange={(v) => tuning.change(patchFor(params, name, v))} />
          ))}
        </div>
      ))}
      {error && <div style={S.error}>{t('Výpočet v prohlížeči selhal. Načtěte stránku znovu.')}</div>}
      {apply.status === 'error' && <div style={S.error}>{t('Přepočet se nepovedl: {msg}', { msg: apply.error })}</div>}
      {running && (
        <div style={S.bar}><div style={{ width: `${apply.progress}%`, height: '100%', background: 'var(--forest)', transition: 'width 0.3s' }} /></div>
      )}
      {(dirty || running) && (
        <button className="tap" style={{ ...S.btn, ...S.primary, opacity: running ? 0.6 : 1 }} disabled={running} onClick={tuning.submit}>
          {running ? t('Přepočítávám PNG a GPKG…') : t('Přepočítat PNG a GPKG')}
        </button>
      )}
      {dirty && !running && <button className="tap" style={S.btn} onClick={tuning.reset}>{t('Vrátit původní nastavení')}</button>}
      {!dirty && apply.status === 'done' && <div style={S.note}>{t('PNG a GPKG odpovídají nastavení.')}</div>}
    </>
  );
}

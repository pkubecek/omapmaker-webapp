import React from 'react';
import { useT } from '../i18n';

const TABS = [
  { key: 'settings', label: 'Nastavení', icon: '⚙' },
  { key: 'map',      label: 'Mapa',      icon: '🗺' },
  { key: 'output',   label: 'Výstup',    icon: '📄' },
];

const FILL = 'minmax(0, 1fr)';

const S = {
  pane: { display: 'flex', minWidth: 0, minHeight: 0, overflow: 'hidden' },
  tab: (active, landscape) => ({
    flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
    gap: 3, border: 'none', background: 'none', cursor: 'pointer',
    fontSize: 10, fontFamily: 'var(--mono)', WebkitTapHighlightColor: 'transparent',
    color: active ? 'var(--accent-strong)' : 'var(--text-muted)',
    boxShadow: active ? `inset ${landscape ? '2px 0' : '0 2px'} 0 var(--accent-strong)` : 'none',
    transition: 'color 0.15s',
  }),
  tabIcon: { fontSize: 20, lineHeight: 1 },
  segment: (active) => ({
    flex: 1, padding: '10px 0', border: 'none', background: 'none', cursor: 'pointer',
    fontSize: 12, fontWeight: 600, fontFamily: 'var(--sans)',
    color: active ? 'var(--accent-strong)' : 'var(--text-secondary)',
    borderBottom: `2px solid ${active ? 'var(--accent-strong)' : 'transparent'}`,
  }),
};

// Kam v mřížce patří který panel; null = v tomhle režimu schovaný
function arrange(mode, landscape, pane) {
  if (mode === 'desktop') {
    return {
      grid: { gridTemplateColumns: `auto ${FILL} auto`, gridTemplateRows: FILL },
      settings: '1 / 1', map: '1 / 2', output: '1 / 3',
    };
  }
  if (mode === 'tablet') {
    const side = pane === 'output' ? 'output' : 'settings';
    return {
      grid: { gridTemplateColumns: `${FILL} clamp(320px, 36%, 380px)`, gridTemplateRows: `auto ${FILL}` },
      map: '1 / 1 / 3 / 2', nav: '1 / 2', settings: null, output: null, [side]: '2 / 2',
    };
  }
  return {
    grid: landscape
      ? { gridTemplateColumns: `72px ${FILL}`, gridTemplateRows: FILL }
      : { gridTemplateColumns: FILL, gridTemplateRows: `${FILL} auto` },
    settings: null, map: null, output: null,
    [pane]: landscape ? '1 / 2' : '1 / 1',
    nav: landscape ? '1 / 1' : '2 / 1',
  };
}

/**
 * Rozložení aplikace pro všechna zařízení. Panely zůstávají ve stromu na stejném
 * místě a mění se jen mřížka, takže otočení displeje nic nezahodí (rozběhnuté
 * stahování, pozici mapy, otevřený výsledek).
 */
export default function Layout({ mode, landscape, pane, onPane, settingsPane, mapPane, outputPane }) {
  const t = useT();
  const at = arrange(mode, landscape, pane);
  const place = (name) => (at[name] ? { ...S.pane, gridArea: at[name] } : { display: 'none' });
  const border = '0.5px solid var(--panel-border)';

  return (
    <div style={{ display: 'grid', height: '100%', overflow: 'hidden', ...at.grid }}>
      <div style={place('settings')}>{settingsPane}</div>
      <div style={place('map')}>{mapPane}</div>
      <div style={place('output')}>{outputPane}</div>

      {mode === 'tablet' && (
        <nav style={{ gridArea: at.nav, display: 'flex', background: 'var(--panel-bg)', borderLeft: border, borderBottom: border }}>
          {TABS.filter((x) => x.key !== 'map').map((x) => {
            const active = (x.key === 'output') === (pane === 'output');
            return (
              <button key={x.key} className="tap" style={S.segment(active)} aria-pressed={active} onClick={() => onPane(x.key)}>
                {t(x.label)}
              </button>
            );
          })}
        </nav>
      )}
      {mode === 'phone' && (
        <nav className={landscape ? undefined : 'tab-bar'} style={{
          gridArea: at.nav, display: 'flex', background: 'var(--panel-bg)',
          flexDirection: landscape ? 'column' : 'row',
          borderRight: landscape ? border : 'none', borderTop: landscape ? 'none' : border,
        }}>
          {TABS.map((x) => (
            <button key={x.key} style={S.tab(pane === x.key, landscape)}
              aria-pressed={pane === x.key} onClick={() => onPane(x.key)}>
              <span style={S.tabIcon}>{x.icon}</span>
              {t(x.label)}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
}

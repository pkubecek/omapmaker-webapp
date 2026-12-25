import React from 'react';
import { useTheme } from '../theme';
import { APP_VERSION } from './WhatsNewModal';
import { useLang, useT } from '../i18n';

const styles = {
  bar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '0 16px',
    height: 48,
    background: 'var(--panel-bg)',
    color: 'var(--text-primary)',
    fontFamily: 'var(--heading)',
    fontSize: 13,
    flexShrink: 0,
    borderBottom: '3px solid transparent',
    borderImage: 'var(--brand-gradient) 1',
  },
  brand: {
    display: 'flex',
    alignItems: 'center',
    gap: 10,
    fontWeight: 700,
    fontSize: 15,
    letterSpacing: '0.01em',
  },
  logo: {
    width: 28,
    height: 28,
    borderRadius: 7,
    flexShrink: 0,
  },
  version: { opacity: 0.35, fontWeight: 400 },
  versionBtn: {
    opacity: 0.45, fontWeight: 400, fontSize: 'inherit', fontFamily: 'inherit',
    color: 'inherit', background: 'none', border: 'none', padding: '2px 4px',
    cursor: 'pointer', textDecoration: 'underline dotted', textUnderlineOffset: 3,
    transition: 'opacity 0.15s',
  },
  status: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0, fontSize: 11, color: 'var(--text-secondary)', fontFamily: 'var(--mono)' },
  actions: { display: 'flex', gap: 8 },
  btn: {
    background: 'none',
    border: '0.5px solid var(--panel-border)',
    color: 'var(--text-primary)',
    padding: '5px 12px',
    borderRadius: 'var(--radius-sm)',
    fontSize: 11,
    fontFamily: 'var(--heading)',
    whiteSpace: 'nowrap',
    flexShrink: 0,
    cursor: 'pointer',
    display: 'flex',
    alignItems: 'center',
    gap: 5,
    transition: 'border-color 0.15s',
  },
  btnPrimary: {
    background: 'var(--brand-gradient)',
    borderColor: 'transparent',
    color: '#fff',
  },
  themeBtn: {
    background: 'none',
    border: '0.5px solid var(--panel-border)',
    color: 'var(--text-secondary)',
    width: 30,
    height: 30,
    borderRadius: 'var(--radius-md)',
    cursor: 'pointer',
    fontSize: 15,
    lineHeight: 1,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  right: { display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 },
  btnDisabled: {
    opacity: 0.4,
    cursor: 'not-allowed',
  },
};

export default function Topbar({ status, isMobile, onFeedback, onShowNews }) {
  const { theme, toggle } = useTheme();
  const { lang, setLang } = useLang();
  const t = useT();
  const dark = theme === 'dark';
  const nextLang = lang === 'cs' ? 'en' : 'cs';
  return (
    <div style={isMobile ? { ...styles.bar, padding: '0 10px' } : styles.bar}>
      <div style={styles.brand}>
        <img src={`${process.env.PUBLIC_URL}/logo64.png`} alt="" style={styles.logo} />
        OMapMaker
        {onShowNews ? (
          <button
            style={styles.versionBtn}
            onClick={onShowNews}
            title={t('Novinky a historie verzí')}
            aria-label={t('Novinky a historie verzí')}
            onMouseEnter={(e) => { e.currentTarget.style.opacity = 0.8; }}
            onMouseLeave={(e) => { e.currentTarget.style.opacity = 0.45; }}
          >
            v{APP_VERSION}
          </button>
        ) : (
          <span style={styles.version}>v{APP_VERSION}</span>
        )}
      </div>
      <div style={isMobile ? { ...styles.right, gap: 6 } : styles.right}>
        {!isMobile && <span style={styles.status}>{status}</span>}
        {onFeedback && (
          <button
            className="tap"
            style={isMobile ? styles.themeBtn : styles.btn}
            onClick={onFeedback}
            title={t('Nahlásit chybu nebo poslat nápad')}
            aria-label={t('Nahlásit chybu nebo poslat nápad')}
          >
            {isMobile ? '✉' : <>✉ {t('Zpětná vazba')}</>}
          </button>
        )}
        <button
          className="tap"
          style={{ ...styles.themeBtn, fontSize: 11, fontWeight: 600, fontFamily: 'var(--mono)' }}
          onClick={() => setLang(nextLang)}
          title={nextLang === 'en' ? 'Switch to English' : 'Přepnout do češtiny'}
          aria-label={nextLang === 'en' ? 'Switch to English' : 'Přepnout do češtiny'}
        >
          {nextLang === 'cs' ? 'CZ' : 'EN'}
        </button>
        <button
          className="tap"
          style={styles.themeBtn}
          onClick={toggle}
          title={dark ? t('Přepnout na světlý režim') : t('Přepnout na tmavý režim')}
          aria-label={dark ? t('Přepnout na světlý režim') : t('Přepnout na tmavý režim')}
        >
          {dark ? '☀' : '☾'}
        </button>
      </div>
    </div>
  );
}

/**
 * Jednoduché překlady CZ / EN.
 *
 * Klíčem je přímo český text:  t('Stáhnout')  →  'Download' v angličtině.
 * Chybí-li překlad, zobrazí se čeština (nic se nerozbije).
 * Proměnné:  t('Dlaždice {i}/{n}', { i: 1, n: 4 }).
 *
 * V komponentách:      const t = useT();
 * Mimo React (api.js): import { t } from './i18n';
 */
import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import EN from './locales/en';

export const LANGS = ['cs', 'en'];
const KEY = 'omapmaker_lang';

function detectLang() {
  try {
    const saved = localStorage.getItem(KEY);
    if (LANGS.includes(saved)) return saved;
  } catch { /* private mode */ }
  const nav = (navigator.languages && navigator.languages[0]) || navigator.language || 'cs';
  // čeština a slovenština → česky, ostatní anglicky
  return /^(cs|sk)\b/i.test(nav) ? 'cs' : 'en';
}

let current = detectLang();

export function getLang() {
  return current;
}

const reportedMissing = new Set();

export function t(text, vars) {
  if (current === 'en' && EN[text] === undefined && process.env.NODE_ENV !== 'production'
      && /[^\x00-\x7F]/.test(text) && !reportedMissing.has(text)) {
    reportedMissing.add(text);
    console.warn('[i18n] chybí anglický překlad:', text);
  }
  let s = current === 'en' && EN[text] !== undefined ? EN[text] : text;
  if (vars) {
    s = s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] !== undefined ? String(vars[k]) : m));
  }
  return s;
}

const LangContext = createContext({ lang: current, setLang: () => {} });

export function LangProvider({ children }) {
  const [lang, setLangState] = useState(current);
  const setLang = useCallback((l) => {
    if (!LANGS.includes(l)) return;
    current = l;
    try { localStorage.setItem(KEY, l); } catch { /* ignore */ }
    setLangState(l);
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang;
    document.title = t('OMapMaker – generátor map pro orientační běh');
  }, [lang]);
  return <LangContext.Provider value={{ lang, setLang }}>{children}</LangContext.Provider>;
}

export function useLang() {
  return useContext(LangContext);
}

/** Vrací t(); komponenta se při změně jazyka překreslí. */
export function useT() {
  // lang v závislostech → nová funkce při změně jazyka (překreslí memoizované potomky)
  const { lang } = useContext(LangContext);
  return useCallback((text, vars) => (lang ? t(text, vars) : text), [lang]);
}

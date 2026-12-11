import React, { useEffect, useState } from 'react';
import { sendFeedback } from '../api';
import { useLang, useT } from '../i18n';

// Formulář pro hlášení chyb a nápadů. Backend z něj založí GitHub issue
// ve veřejném repozitáři — proto se nesbírá e-mail ani jiný kontakt.

const KINDS = [
  { key: 'bug', icon: '🐞', label: 'Chyba' },
  { key: 'idea', icon: '💡', label: 'Nápad' },
  { key: 'other', icon: '💬', label: 'Jiné' },
];

const S = {
  overlay: {
    position: 'fixed', inset: 0, background: 'rgba(15,42,54,0.6)', zIndex: 10000,
    display: 'flex', alignItems: 'center', justifyContent: 'center',
  },
  modal: {
    background: 'var(--panel-bg)', borderRadius: 12, width: 480, maxWidth: '95vw', maxHeight: '90vh',
    display: 'flex', flexDirection: 'column', overflow: 'hidden', boxShadow: '0 12px 48px rgba(0,0,0,0.2)',
  },
  header: {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
    padding: '16px 22px 12px', background: 'var(--brand-gradient)', color: '#fff',
  },
  title: { fontFamily: 'var(--heading)', fontSize: 15, fontWeight: 700 },
  subtitle: { fontSize: 11, opacity: 0.85, marginTop: 2 },
  closeBtn: {
    background: 'none', border: 'none', color: '#fff', fontSize: 20, cursor: 'pointer',
    opacity: 0.7, lineHeight: 1, padding: '2px 6px',
  },
  body: { overflowY: 'auto', padding: '18px 22px', display: 'flex', flexDirection: 'column', gap: 12 },
  kinds: { display: 'flex', gap: 8 },
  kindBtn: (active) => ({
    flex: 1, padding: '8px 0', borderRadius: 8, cursor: 'pointer',
    border: active ? '1px solid var(--accent-strong)' : '0.5px solid var(--panel-border)',
    background: active ? 'var(--accent-soft)' : 'var(--surface)',
    color: active ? 'var(--accent-strong)' : 'var(--text-primary)',
    fontSize: 12, fontFamily: 'var(--sans)', fontWeight: active ? 600 : 400,
  }),
  label: { fontSize: 11, color: 'var(--text-secondary)', marginBottom: 4 },
  textarea: {
    width: '100%', boxSizing: 'border-box', minHeight: 120, resize: 'vertical',
    padding: '8px 10px', borderRadius: 8, border: '0.5px solid var(--panel-border)',
    background: 'var(--surface)', color: 'var(--text-primary)', fontSize: 12,
    fontFamily: 'var(--sans)', lineHeight: 1.5,
  },
  attach: {
    padding: '8px 12px', borderRadius: 8, fontSize: 11, lineHeight: 1.5,
    background: 'var(--surface)', border: '0.5px solid var(--panel-border)', color: 'var(--text-secondary)',
  },
  notice: {
    padding: '8px 12px', borderRadius: 8, fontSize: 11, lineHeight: 1.5,
    background: 'var(--info-soft-bg)', border: '0.5px solid var(--info-soft-border)', color: 'var(--accent-strong)',
  },
  error: { fontSize: 12, color: '#c96a3a' },
  footer: {
    display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '12px 22px',
    borderTop: '0.5px solid var(--panel-border)', background: 'var(--surface)',
  },
  secondary: {
    padding: '8px 16px', borderRadius: 6, border: '0.5px solid var(--panel-border)', background: 'none',
    color: 'var(--text-primary)', fontSize: 12, cursor: 'pointer', fontFamily: 'inherit',
  },
  primary: (disabled) => ({
    padding: '8px 20px', borderRadius: 6, border: 'none', background: 'var(--brand-gradient)', color: '#fff',
    fontSize: 12, cursor: disabled ? 'not-allowed' : 'pointer', fontFamily: 'inherit', opacity: disabled ? 0.5 : 1,
  }),
  // honeypot: lidé ho nevidí, roboti vyplní
  trap: { position: 'absolute', left: -10000, width: 1, height: 1, opacity: 0 },
};

export default function FeedbackModal({ initialKind = 'bug', context = null, appVersion, onClose }) {
  const t = useT();
  const { lang } = useLang();
  const isJobError = initialKind === 'job_error';
  const [kind, setKind] = useState(isJobError ? 'job_error' : initialKind);
  const [message, setMessage] = useState('');
  const [trap, setTrap] = useState('');
  const [state, setState] = useState('edit'); // edit | sending | sent
  const [error, setError] = useState(null);
  const [issueUrl, setIssueUrl] = useState(null);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const minLen = isJobError ? 0 : 5;
  const canSend = state === 'edit' && message.trim().length >= minLen;

  const submit = async () => {
    if (!canSend) return;
    setState('sending');
    setError(null);
    try {
      const res = await sendFeedback({
        kind,
        message: message.trim(),
        website: trap,
        context: {
          ...(context || {}),
          app_version: appVersion,
          lang,
          url: window.location.href,
          user_agent: navigator.userAgent,
        },
      });
      setIssueUrl(res.issue_url || null);
      setState('sent');
    } catch (err) {
      const status = err.response?.status;
      setError(status === 429
        ? t('Příliš mnoho hlášení najednou. Zkuste to prosím za pár minut.')
        : t('Odeslání se nepodařilo: {msg}', { msg: err.response?.data?.detail || err.message }));
      setState('edit');
    }
  };

  const attachInfo = [];
  if (context?.error) attachInfo.push(t('chybovou hlášku'));
  if (context?.job_id) attachInfo.push(t('ID úlohy a její stav'));
  if (context?.download_id) attachInfo.push(t('ID stahování a jeho stav'));
  if (context?.log?.length) attachInfo.push(t('log z aplikace ({n} řádků)', { n: context.log.length }));
  if (context?.bbox) attachInfo.push(t('vybraná oblast'));

  return (
    <div
      style={S.overlay}
      role="dialog"
      aria-modal="true"
      aria-labelledby="feedback-title"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div style={S.modal}>
        <div style={S.header}>
          <div>
            <div style={S.title} id="feedback-title">
              {isJobError ? t('Nahlásit chybu') : t('Zpětná vazba')}
            </div>
            <div style={S.subtitle}>
              {isJobError
                ? t('Pomozte nám chybu najít a opravit')
                : t('Našli jste chybu nebo máte nápad? Napište nám.')}
            </div>
          </div>
          <button style={S.closeBtn} onClick={onClose} aria-label={t('Zavřít')}>×</button>
        </div>

        {state === 'sent' ? (
          <div style={S.body}>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>
              ✓ {t('Díky, hlášení jsme dostali.')}
            </div>
            {issueUrl ? (
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
                {t('Stav řešení a odpověď můžete sledovat tady:')}{' '}
                <a href={issueUrl} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--accent-strong)' }}>
                  {issueUrl.replace('https://github.com/', '')}
                </a>
              </div>
            ) : (
              <div style={{ fontSize: 12, color: 'var(--text-secondary)', lineHeight: 1.55 }}>
                {t('Podíváme se na něj co nejdřív.')}
              </div>
            )}
          </div>
        ) : (
          <div style={S.body}>
            {!isJobError && (
              <div style={S.kinds} role="radiogroup" aria-label={t('Typ hlášení')}>
                {KINDS.map((k) => (
                  <button
                    key={k.key}
                    role="radio"
                    aria-checked={kind === k.key}
                    style={S.kindBtn(kind === k.key)}
                    onClick={() => setKind(k.key)}
                  >
                    {k.icon} {t(k.label)}
                  </button>
                ))}
              </div>
            )}

            <div>
              <div style={S.label}>
                {isJobError
                  ? t('Co jste dělali, než chyba nastala? (nepovinné)')
                  : kind === 'idea'
                    ? t('Popište svůj nápad')
                    : kind === 'bug'
                      ? t('Co se stalo a co jste čekali?')
                      : t('Vaše zpráva')}
              </div>
              <textarea
                style={S.textarea}
                value={message}
                maxLength={5000}
                onChange={(e) => setMessage(e.target.value)}
                autoFocus
              />
              <input
                style={S.trap}
                tabIndex={-1}
                autoComplete="off"
                aria-hidden="true"
                value={trap}
                onChange={(e) => setTrap(e.target.value)}
                name="website"
              />
            </div>

            {attachInfo.length > 0 && (
              <div style={S.attach}>
                📎 {t('Automaticky přiložíme')}: {attachInfo.join(', ')}.
              </div>
            )}

            <div style={S.notice}>
              {t('Hlášení se zveřejní jako issue na GitHubu projektu. Nepište do něj osobní údaje.')}
            </div>

            {error && <div style={S.error}>{error}</div>}
          </div>
        )}

        <div style={S.footer}>
          {state === 'sent' ? (
            <button style={S.primary(false)} onClick={onClose}>{t('Zavřít')}</button>
          ) : (
            <>
              <button style={S.secondary} onClick={onClose}>{t('Zrušit')}</button>
              <button style={S.primary(!canSend)} onClick={submit} disabled={!canSend}>
                {state === 'sending' ? t('Odesílám…') : t('Odeslat')}
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

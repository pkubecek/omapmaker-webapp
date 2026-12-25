import React, { useState } from 'react';
import { useT } from '../i18n';

// Historie verzí je v RELEASES (dole), nejnovější první. Při vydání s novinkami
// přidat nový záznam NA ZAČÁTEK — okno se pak každému vracejícímu se
// uživateli ukáže jednou a starší verze zůstanou dostupné v historii.
export const WHATS_NEW_KEY = 'omapmaker_whatsnew_seen';

export let APP_VERSION; // nastaví se z RELEASES níže

export function whatsNewSeen() {
  try { return localStorage.getItem(WHATS_NEW_KEY) === APP_VERSION; } catch { return true; }
}

export function markWhatsNewSeen() {
  try { localStorage.setItem(WHATS_NEW_KEY, APP_VERSION); } catch { /* private mode apod. */ }
}

// Mapové znaky (rozměry podle symbols10.xml, 1 mm na mapě = 16 px):
// 407 šrafa á 1,26 mm, čára 0,18 mm; 409 á 0,63 mm, čára 0,21 mm.
// Barvy jako v mapě.
const MAP_GREEN = '#3dff17';
const MAP_BROWN = '#d15c00';
const SYMBOL_407 = { spacing: 20.2, width: 2.9 };
const SYMBOL_409 = { spacing: 10.1, width: 3.4 };

function HatchSwatch({ spacing, width, w = 36, h = 36 }) {
  const xs = [];
  for (let x = spacing / 2; x < w; x += spacing) xs.push(x);
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" style={{ display: 'block' }}>
      <rect width={w} height={h} fill="#fff" />
      {xs.map((x) => (
        <line key={x} x1={x} y1="0" x2={x} y2={h} stroke={MAP_GREEN} strokeWidth={width} />
      ))}
    </svg>
  );
}

function SlopeLineIcon() {
  // uzavřená vrstevnice jámy se spádovkou směřující dovnitř
  return (
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true" style={{ display: 'block' }}>
      <rect width="36" height="36" fill="#fff" />
      <ellipse cx="18" cy="19" rx="12" ry="10" fill="none" stroke={MAP_BROWN} strokeWidth="2.2" />
      <line x1="18" y1="9" x2="18" y2="16" stroke={MAP_BROWN} strokeWidth="2.2" />
    </svg>
  );
}

function LandformsIcon() {
  // kupka (109, plný bod), prohlubeň (111, oblouček) a jáma (112, „V“)
  return (
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true" style={{ display: 'block' }}>
      <rect width="36" height="36" fill="#fff" />
      <circle cx="18" cy="10" r="4" fill={MAP_BROWN} />
      <path d="M5 20 A5 5 0 0 0 15 20" fill="none" stroke={MAP_BROWN} strokeWidth="2.2" />
      <path d="M21 20 L26 29 L31 20" fill="none" stroke={MAP_BROWN} strokeWidth="2.2" />
    </svg>
  );
}

function GullyIcon() {
  // erozní rýha (107) protínající vrstevnice
  return (
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true" style={{ display: 'block' }}>
      <rect width="36" height="36" fill="#fff" />
      <path d="M0 13 Q12 11 18 6 Q24 11 36 13 M0 27 Q12 25 18 20 Q24 25 36 27" fill="none" stroke={MAP_BROWN} strokeWidth="1.4" />
      <path d="M18 3 L17 14 L19 23 L18 33" fill="none" stroke={MAP_BROWN} strokeWidth="3.4" strokeLinecap="round" />
    </svg>
  );
}

const NEWS_1_7 = [
  {
    icon: '🎚',
    title: 'Ladění hotové mapy',
    desc: 'Interval a vyhlazení vrstevnic, výšky vegetace, sklon skal i velikost kupek a prohlubní teď můžete měnit posuvníky přímo v okně hotové mapy a výsledek hned vidíte. Klikněte v něm na „Doladit mapu“. Až budete spokojení, tlačítkem „Přepočítat PNG a GPKG“ se nastavení přenese i do souborů ke stažení.',
  },
  {
    icon: '📱',
    title: 'Tablety a telefony',
    desc: 'Aplikace se přizpůsobí displeji na výšku i na šířku. Na tabletu je mapa vedle panelu s nastavením a výstupem, na telefonu se mezi nimi přepíná. Otočením se nic neztratí, ani rozběhnuté stahování.',
  },
  {
    icon: '🪨',
    title: 'Skály podle skutečného tvaru',
    desc: 'Skalní věže a bloky se kreslí jako půdorys (206) a mezi nimi zůstávají volné průchody. Holé stěny, třeba v lomu, jsou čáry po horní hraně s čárkami po svahu (201, nízké 202).',
  },
  {
    icon: '📍',
    title: 'Georeferencované PNG',
    desc: 'Mapa v PNG se teď stahuje v ZIPu i s world file a souřadnicovým systémem. Po rozbalení se v QGIS a dalších GIS programech rovnou zobrazí na správném místě.',
  },
  {
    icon: '🌐',
    title: 'Průběh a chyby i v angličtině',
    desc: 'V anglické verzi se teď anglicky zobrazuje i průběh stahování a generování, log a chybové hlášky.',
  },
  {
    icon: '🔧',
    title: 'Opravy',
    desc: 'Opakované stažení stejné oblasti v Česku je rychlejší. Když chybí model povrchu nebo nepokrývá celou oblast, aplikace na to upozorní.',
  },
];

const NEWS_1_6 = [
  {
    icon: <LandformsIcon />,
    title: 'Kupky, prohlubně a jámy',
    desc: 'Malé tvary terénu se teď hledají podle výšky nad okolním svahem, takže se najdou i na svahu, kde je dřívější verze přehlížela. Prohlubně se strmými stěnami se kreslí jako jáma (112). Tvary těsně u cest, vody a budov se vynechávají — bývají to náspy a výkopy.',
    note: 'Česká výšková data jsou řídká: tvary kolem jednoho metru se v nich často ztrácejí a některé nálezy mohou být plané. Berte je jako tipy k ověření v terénu.',
  },
  {
    icon: <GullyIcon />,
    title: 'Erozní rýhy',
    desc: 'Zářezy ve svahu hluboké aspoň 1 m a dlouhé aspoň 30 m se nově kreslí jako erozní rýha (107). Najdete je v PNG i v GPKG pro OOMapper a vypínají se spolu s vrstevnicemi. Ve sprintovém měřítku 1:4 000 se nekreslí.',
  },
  {
    icon: '〰',
    title: 'Méně zbytečných pomocných vrstevnic',
    desc: 'Pomocné vrstevnice (103) se kreslí jen tam, kde opravdu upřesňují tvar terénu, a ne jako další vrstevnice po celém svahu. Mapa je čitelnější a blíž pravidlům ISOM 2017-2.',
  },
  {
    icon: '🌲',
    title: 'Přesnější vegetace',
    desc: 'Výchozí hranice výšky porostu jsou nově 8 a 14 m (dříve 6 a 12 m) — vyšly tak při srovnání se skutečnou mapou pro orientační běh. Vlastní hodnoty si můžete dál nastavit v parametrech.',
  },
  {
    icon: '⬇',
    title: 'Stahování a velké oblasti',
    desc: 'Vybrat můžete oblast do 7 × 7 km. Velké oblasti si zachovají víc detailů, protože se data už neředí náhodně. Dlaždice z ČÚZK se stahují po dvou naráz. Ze ZABAGED se nově berou i liniové skupiny balvanů (207).',
  },
];

const NEWS_1_5 = [
  {
    icon: '🌐',
    title: 'Anglická verze',
    desc: 'OMapMaker je teď i v angličtině. Jazyk se nastaví podle prohlížeče a přepnout ho můžete kdykoli tlačítkem EN / CZ v horní liště.',
  },
  {
    icon: '✉',
    title: 'Hlášení chyb a zpětná vazba',
    desc: 'Tlačítkem „Zpětná vazba“ v horní liště nám pošlete chybu nebo nápad. Když stahování nebo generování mapy selže, objeví se tlačítko „Nahlásit chybu“, které k hlášení samo přiloží log a parametry — nic nemusíte kopírovat.',
  },
  {
    icon: <SlopeLineIcon />,
    title: 'Spádovky ve velkých prohlubních',
    desc: 'Ve velkých uzavřených prohlubních, kde z vrstevnic nejde poznat, jestli jde o jámu, nebo o kopec, se teď automaticky kreslí spádovky — krátké čárky na vrstevnici směrem dolů. Jen tam, kde jsou potřeba: na nejvnitřnější vrstevnici prohlubně. Najdete je v PNG i v GPKG pro OOMapper.',
    image: 'news/spadovky-1.5.png',
    imageAlt: 'Ukázka mapy: uzavřená vrstevnice jámy se spádovkou směřující dovnitř',
  },
  {
    icon: <HatchSwatch {...SYMBOL_409} />,
    title: 'Podrost — šrafy 407 a 409',
    desc: 'Z LiDAR mračna bodů se nově počítá hustota keřů a mladého porostu ve výšce 0,5–2,5 m pod korunami stromů. Místa s hustým podrostem se vykreslí svislými zelenými šrafami: 407 pomalý běh a 409 chůze. Šrafy patří do vrstvy Vegetace a vypínají se spolu s ní.',
    symbols: [
      { code: '407', name: 'Pomalý běh, dobrá viditelnost', ...SYMBOL_407 },
      { code: '409', name: 'Chůze, dobrá viditelnost', ...SYMBOL_409 },
    ],
    availability: [
      { ok: true, text: 'Polsko, Švýcarsko, Francie' },
      { ok: false, text: 'Česko, Rakousko, Německo, Itálie — dostupná data podrost nezachycují (obsahují jen model terénu a povrchu)' },
    ],
    note: 'Stažení dat pro podrost trvá déle — ve Švýcarsku a ve Francii počítejte s několika minutami navíc na km². Francouzská data jsou často snímaná bez listí, podrost tam proto může vyjít slabší. Jde o první verzi: budeme rádi za zpětnou vazbu z terénu.',
  },
  {
    icon: '🔧',
    title: 'Opravy',
    desc: 'Opraveny občasné chyby při sledování průběhu stahování dat.',
  },
];

// Historie verzí, nejnovější první. date = měsíc vydání (YYYY-MM), nepovinné.
export const RELEASES = [
  { version: '1.7', items: NEWS_1_7 },
  { version: '1.6', items: NEWS_1_6 },
  { version: '1.5', items: NEWS_1_5 },
];
APP_VERSION = RELEASES[0].version;

const S = {
  overlay: {
    position: 'fixed', inset: 0,
    background: 'rgba(15,42,54,0.6)',
    zIndex: 9999,
    display: 'flex', alignItems: 'center', justifyContent: 'center',
  },
  modal: {
    background: 'var(--panel-bg)',
    borderRadius: 12,
    width: 560,
    maxWidth: '95vw',
    maxHeight: '92%',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
    boxShadow: '0 12px 48px rgba(0,0,0,0.2)',
  },
  header: {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
    padding: '18px 24px 14px',
    background: 'var(--brand-gradient)',
    color: '#fff',
  },
  headerLeft: { display: 'flex', alignItems: 'center', gap: 10 },
  badge: {
    fontFamily: 'IBM Plex Mono, monospace', fontSize: 11, fontWeight: 600,
    padding: '3px 8px', borderRadius: 6,
    background: 'rgba(255,255,255,0.2)', border: '0.5px solid rgba(255,255,255,0.45)',
  },
  title: { fontFamily: 'var(--heading)', fontSize: 15, fontWeight: 700, letterSpacing: '0.01em' },
  subtitle: { fontSize: 11, opacity: 0.85, fontFamily: 'IBM Plex Mono, monospace', marginTop: 2 },
  closeBtn: {
    background: 'none', border: 'none', color: '#fff',
    fontSize: 20, cursor: 'pointer', opacity: 0.6, lineHeight: 1,
    padding: '2px 6px',
  },
  body: { overflowY: 'auto', padding: '20px 24px 24px', display: 'flex', flexDirection: 'column', gap: 12 },
  item: {
    display: 'flex', gap: 12, padding: 14,
    borderRadius: 8, background: 'var(--surface)',
    border: '0.5px solid var(--panel-border)',
  },
  icon: {
    fontSize: 20, flexShrink: 0, width: 36, height: 36,
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    background: 'var(--accent-soft)', borderRadius: 8,
    color: 'var(--accent-strong)', fontWeight: 700,
  },
  iconSymbol: {
    flexShrink: 0, width: 36, height: 36, borderRadius: 6, overflow: 'hidden',
    border: '0.5px solid var(--panel-border)',
  },
  legend: { display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 10 },
  legendItem: { display: 'flex', alignItems: 'center', gap: 8 },
  legendSwatch: {
    borderRadius: 4, overflow: 'hidden', flexShrink: 0,
    border: '0.5px solid var(--panel-border)',
  },
  legendCode: { fontFamily: 'IBM Plex Mono, monospace', fontSize: 11, fontWeight: 600, color: 'var(--text-primary)' },
  legendName: { fontSize: 11, color: 'var(--text-secondary)' },
  itemTitle: { fontSize: 13, fontWeight: 600, marginBottom: 5, color: 'var(--text-primary)' },
  itemDesc: { fontSize: 11.5, color: 'var(--text-secondary)', lineHeight: 1.55 },
  itemRow: { display: 'flex', gap: 12, alignItems: 'flex-start', flexWrap: 'wrap' },
  image: {
    width: 120, height: 120, objectFit: 'cover', flexShrink: 0,
    borderRadius: 6, border: '0.5px solid var(--panel-border)', background: '#fff',
  },
  availTitle: {
    fontFamily: 'IBM Plex Mono, monospace', fontSize: 9, fontWeight: 600,
    letterSpacing: '0.06em', color: 'var(--accent-strong)', margin: '10px 0 4px',
  },
  availRow: { display: 'flex', gap: 6, fontSize: 11.5, lineHeight: 1.5, color: 'var(--text-primary)' },
  note: {
    marginTop: 10, padding: '8px 12px',
    background: 'var(--info-soft-bg)', border: '0.5px solid var(--info-soft-border)',
    borderRadius: 8, fontSize: 11, color: 'var(--accent-strong)', lineHeight: 1.5,
  },
  footer: {
    display: 'flex', alignItems: 'center', justifyContent: 'flex-end',
    padding: '12px 24px',
    borderTop: '0.5px solid var(--panel-border)',
    background: 'var(--surface)',
  },
  versions: {
    display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap',
    padding: '10px 24px', borderBottom: '0.5px solid var(--panel-border)', background: 'var(--surface)',
  },
  versionsLabel: { fontSize: 11, color: 'var(--text-secondary)', marginRight: 4 },
  versionChip: (active) => ({
    fontFamily: 'IBM Plex Mono, monospace', fontSize: 11, fontWeight: active ? 700 : 500,
    padding: '3px 10px', borderRadius: 999, cursor: 'pointer',
    border: active ? '1px solid var(--accent-strong)' : '0.5px solid var(--panel-border)',
    background: active ? 'var(--accent-soft)' : 'transparent',
    color: active ? 'var(--accent-strong)' : 'var(--text-primary)',
  }),
  okBtn: {
    padding: '8px 20px', borderRadius: 6, border: 'none',
    background: 'var(--brand-gradient)', color: '#fff',
    fontSize: 12, cursor: 'pointer', fontFamily: 'inherit',
  },
};

export default function WhatsNewModal({ onClose, history = false }) {
  const t = useT();
  const [version, setVersion] = useState(RELEASES[0].version);
  const release = RELEASES.find((r) => r.version === version) || RELEASES[0];
  const isLatest = release === RELEASES[0];
  const close = () => {
    markWhatsNewSeen();
    onClose();
  };

  return (
    <div
      style={S.overlay}
      role="dialog"
      aria-modal="true"
      aria-labelledby="whatsnew-title"
      onClick={(e) => e.target === e.currentTarget && close()}
    >
      <div style={S.modal}>
        <div style={S.header}>
          <div style={S.headerLeft}>
            <span style={S.badge}>v{release.version}</span>
            <div>
              <div style={S.title} id="whatsnew-title">{history ? t('Historie verzí') : t('Co je nového')}</div>
              <div style={S.subtitle}>
                OMapMaker {release.version}
                {release.date ? ` · ${release.date}` : ''}
                {isLatest ? ` · ${t('aktuální verze')}` : ''}
              </div>
            </div>
          </div>
          <button style={S.closeBtn} onClick={close} aria-label={t('Zavřít')}>×</button>
        </div>

        {(history || RELEASES.length > 1) && (
          <div style={S.versions} role="tablist" aria-label={t('Verze')}>
            <span style={S.versionsLabel}>{t('Verze')}:</span>
            {RELEASES.map((r) => (
              <button
                key={r.version}
                role="tab"
                aria-selected={r.version === release.version}
                style={S.versionChip(r.version === release.version)}
                onClick={() => setVersion(r.version)}
              >
                {r.version}
              </button>
            ))}
          </div>
        )}

        <div style={S.body}>
          {release.items.map((n) => (
            <div style={S.item} key={n.title}>
              <div style={typeof n.icon === 'string' ? S.icon : S.iconSymbol}>{n.icon}</div>
              <div>
                <div style={S.itemTitle}>{t(n.title)}</div>
                {n.image ? (
                  <div style={S.itemRow}>
                    <div style={{ ...S.itemDesc, flex: '1 1 200px' }}>{t(n.desc)}</div>
                    <img
                      src={`${process.env.PUBLIC_URL}/${n.image}`}
                      alt={n.imageAlt ? t(n.imageAlt) : ''}
                      style={S.image}
                    />
                  </div>
                ) : (
                  <div style={S.itemDesc}>{t(n.desc)}</div>
                )}
                {n.symbols && (
                  <div style={S.legend}>
                    {n.symbols.map((sym) => (
                      <div style={S.legendItem} key={sym.code}>
                        <div style={S.legendSwatch}>
                          <HatchSwatch spacing={sym.spacing} width={sym.width} w={64} h={40} />
                        </div>
                        <div>
                          <div style={S.legendCode}>{sym.code}</div>
                          <div style={S.legendName}>{t(sym.name)}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
                {n.availability && (
                  <>
                    <div style={S.availTitle}>{t('KDE TO FUNGUJE')}</div>
                    {n.availability.map((a) => (
                      <div style={S.availRow} key={a.text}>
                        <span aria-hidden="true">{a.ok ? '✅' : '—'}</span>
                        <span style={a.ok ? null : { color: 'var(--text-secondary)' }}>{t(a.text)}</span>
                      </div>
                    ))}
                  </>
                )}
                {n.note && <div style={S.note}>{t(n.note)}</div>}
              </div>
            </div>
          ))}
        </div>

        <div style={S.footer}>
          <button
            style={S.okBtn}
            onClick={close}
            onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--brand-gradient-hover)'; }}
            onMouseLeave={(e) => { e.currentTarget.style.background = 'var(--brand-gradient)'; }}
          >
            {t('Rozumím')}
          </button>
        </div>
      </div>
    </div>
  );
}

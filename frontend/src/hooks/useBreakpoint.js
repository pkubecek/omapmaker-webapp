import { useState, useEffect } from 'react';

/**
 * phone:   úzké nebo nízké okno (telefon na výšku i na šířku) → jeden panel a přepínač
 * tablet:  mapa a vedle ní přepínatelný panel
 * desktop: všechny tři panely vedle sebe
 */
function read() {
  const width = window.innerWidth, height = window.innerHeight;
  const mode = width < 768 || height < 500 ? 'phone' : width < 1100 ? 'tablet' : 'desktop';
  return { mode, width, height, landscape: width > height };
}

const isTyping = () => /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '');

export function useBreakpoint() {
  const [state, setState] = useState(read);

  useEffect(() => {
    const handler = () => setState((old) => {
      const now = read();
      // Vysunutá klávesnice jen zmenší výšku; rozložení se kvůli ní měnit nemá
      if (now.width === old.width && (now.height === old.height || isTyping())) return old;
      return now;
    });
    window.addEventListener('resize', handler);
    return () => window.removeEventListener('resize', handler);
  }, []);

  return state;
}

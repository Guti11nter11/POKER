// Interruptor «Manual / Automático»: quién aprieta los botones.

import { el, icon } from './util.js';

/** `name` tiene que ser distinto en cada sitio donde se ponga. Devuelve el nodo y cómo cambiarlo desde fuera. */
export function modeSwitch(name, [manual, auto], onChange) {
  const choice = (key, title, text, symbol) => {
    const input = el('input', { type: 'radio', name, value: key, onchange: () => onChange(key === 'auto') });
    return [input, el('label', { class: key }, input, icon(symbol), el('span', {}, el('b', {}, title), el('small', {}, text)))];
  };
  const [byHand, handLabel] = choice('manual', 'Manual', manual, 'i-clic');
  const [byFarol, farolLabel] = choice('auto', 'Automático', auto, 'i-farol');
  byHand.checked = true;
  return {
    node: el('div', { class: 'modo', role: 'radiogroup', 'aria-label': 'Quién juega' }, handLabel, farolLabel),
    set(on) {
      byHand.checked = !on;
      byFarol.checked = on;
    },
  };
}

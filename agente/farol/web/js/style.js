// «Mi manera de jugar»: una barra de más seguridad a más riesgo y unos ajustes finos. Vale para las tres
// secciones a la vez. De serie está en «Estándar», que es siempre la jugada que más gana.

import { el, store } from './util.js';

const STANDARD = { risk: 0, bluffs: 0, hands: 0, friends: 'normales' };
const LEVELS = [
  ['Muy seguro', 'Evita los botes grandes aunque ceda algo de ganancia.'],
  ['Seguro', 'Entre dos jugadas parecidas, la que menos arriesga.'],
  ['Estándar', 'Siempre la jugada que más gana de media.'],
  ['Atrevido', 'Entre dos jugadas parecidas, la que más arriesga.'],
  ['Muy atrevido', 'Busca los botes grandes aunque ceda algo de ganancia.'],
];
const FINE = [
  ['bluffs', 'Faroles', [[-1, 'Menos'], [0, 'Los justos'], [1, 'Más']]],
  ['hands', 'Manos que juega', [[-1, 'Pocas'], [0, 'Las justas'], [1, 'Muchas']]],
  ['friends', 'Tus amigos', [['normales', 'Normales'], ['pagan', 'Lo pagan todo'], ['serios', 'Serios'], ['locos', 'Locos']]],
];

let current = clean(store.get('estilo', {}));
const listeners = new Set();

function clean(value) {
  const out = { ...STANDARD };
  if (Number.isInteger(value?.risk) && Math.abs(value.risk) <= 2) out.risk = value.risk;
  for (const [key, , choices] of FINE) if (choices.some(([v]) => v === value?.[key])) out[key] = value[key];
  return out;
}

const same = (a, b) => Object.keys(STANDARD).every((k) => a[k] === b[k]);

export const style = {
  get: () => current,
  /** Lo que hay que pasarle al motor. */
  options: () => ({ style: { risk: current.risk, bluffs: current.bluffs, hands: current.hands }, friends: current.friends }),
  set(value) {
    const next = clean({ ...current, ...value });
    if (same(next, current)) return;
    current = next;
    store.set('estilo', next);
    for (const tell of listeners) tell(next);
  },
  /** Avisa de cada cambio, venga de la barra que venga. */
  watch(tell) {
    listeners.add(tell);
  },
};

let made = 0;

/** Una barra. Todas las que haya en la página se mueven a la vez. */
export function styleBar() {
  const id = `estilo-${made++}`;
  const name = el('output', { for: id });
  const text = el('p', { class: 'explica' });
  const bar = el('input', { id, type: 'range', min: -2, max: 2, step: 1, oninput: () => style.set({ risk: Number(bar.value) }) });
  const groups = FINE.map(([key, title, choices]) => {
    const buttons = choices.map(([value, label]) => el('button', { type: 'button', onclick: () => style.set({ [key]: value }) }, label));
    return {
      node: el('div', { class: 'afinar' }, el('span', { id: `${id}-${key}` }, title), el('div', { class: 'modos', role: 'group', 'aria-labelledby': `${id}-${key}` }, buttons)),
      draw: () => buttons.forEach((b, i) => b.setAttribute('aria-pressed', String(choices[i][0] === current[key]))),
    };
  });
  const changed = el('span', { class: 'tocado' });
  const back = el('button', { type: 'button', class: 'discreto', onclick: () => style.set(STANDARD) }, 'Volver a estándar');
  const draw = () => {
    const [label, explain] = LEVELS[current.risk + 2];
    bar.value = current.risk;
    bar.setAttribute('aria-valuetext', label);
    name.textContent = label;
    text.textContent = explain;
    groups.forEach((g) => g.draw());
    const touched = FINE.filter(([key]) => current[key] !== STANDARD[key]).length;
    changed.textContent = touched ? ` (${touched} ${touched === 1 ? 'cambiado' : 'cambiados'})` : '';
    back.hidden = same(current, STANDARD);
  };
  listeners.add(draw);
  draw();
  return el('div', { class: 'estilo' },
    el('div', { class: 'estilo-titulo' }, el('label', { for: id }, 'Mi manera de jugar'), name),
    el('div', { class: 'carril' }, bar, el('div', { class: 'extremos', 'aria-hidden': 'true' }, el('span', {}, 'Más seguridad'), el('span', {}, 'Más riesgo'))),
    text,
    el('details', {}, el('summary', {}, 'Ajustes finos', changed), groups.map((g) => g.node)),
    back);
}

// «Lo que piensa Farol»: la decisión, sus razones, lo que gana cada opción y qué pueden llevar los rivales.

import { RANKS, rankText } from './cards.js';
import { el, openDialog, percent, signed, svg } from './util.js';

/** Cómo de clara es la decisión, según la ventaja sobre la segunda opción. */
function clarity(choices) {
  const best = choices.find((c) => c.best);
  const second = Math.max(...choices.filter((c) => !c.best).map((c) => c.ev_bb));
  const gap = best.ev_bb - second;
  if (!Number.isFinite(gap)) return '';
  if (gap < 0.3) return 'Va muy justo: la segunda opción rinde casi lo mismo.';
  return gap > 2 ? 'Lo tiene muy claro.' : '';
}

function meter(decision) {
  const { equity, pot_odds: need, to_call: toCall } = decision;
  const rows = [el('div', { class: 'medidor', role: 'img', 'aria-label': `Ganas el ${percent(equity)} de las veces` + (toCall > 0 ? ` y necesitas el ${percent(need)}` : '') },
    el('span', { class: 'lleno', style: { width: `${equity * 100}%` } }),
    toCall > 0 && el('span', { class: 'marca', style: { left: `${need * 100}%` } }))];
  rows.push(el('p', { class: 'medidor-texto' },
    el('b', {}, `Ganas el ${percent(equity)}`), toCall > 0 ? el('span', {}, `Para pagar necesitas el ${percent(need)}`) : null));
  return el('section', {}, ...rows);
}

function options(decision, chosen) {
  const values = decision.choices.map((c) => c.ev_bb);
  const top = Math.max(0.5, ...values);
  // Una opción desastrosa no debe aplastar a las demás: su barra se corta y el número lo dice todo.
  const floor = Math.max(Math.min(0, ...values), -1.2 * top);
  const span = top - floor;
  const at = (x) => ((Math.min(top, Math.max(floor, x)) - floor) / span) * 100;
  const rows = decision.choices.map((c) => {
    const [from, to] = [at(Math.min(0, c.ev_bb)), at(Math.max(0, c.ev_bb))];
    const mine = chosen && c.action === chosen;
    return el('tr', { class: c.best ? 'mejor' : '' },
      el('th', { scope: 'row' }, c.label, mine ? el('small', {}, ' tu jugada') : null),
      el('td', { class: 'barra' }, el('span', { class: 'cero', style: { left: `${at(0)}%` } }),
        el('span', { class: `valor ${c.ev_bb < 0 ? 'pierde' : ''}`, style: { left: `${from}%`, width: `${Math.max(to - from, 0.6)}%` } })),
      el('td', { class: 'numero', title: c.error_bb ? `Margen de error: ±${signed(2 * c.error_bb).slice(1)}` : 'Retirarse es el punto de partida' }, signed(c.ev_bb)));
  });
  return el('section', {}, el('h3', {}, 'Lo que gana cada opción, en ciegas'),
    el('table', { class: 'opciones' }, el('tbody', {}, rows)));
}

const shade = (w) => `color-mix(in oklab, var(--azul-dato) ${Math.round(w * 100)}%, var(--azul-vacio))`;

/** Cuadrícula de 13 × 13 con las manos que puede llevar un rival. */
export function rangeGrid(grid, big = false) {
  const root = svg('svg', { class: 'rango', viewBox: '0 0 13 13', role: 'img', 'aria-label': 'Manos que puede llevar' });
  for (let row = 0; row < 13; row++) {
    for (let col = 0; col < 13; col++) {
      const w = grid[(12 - row) * 13 + 12 - col];
      const [hi, lo] = row <= col ? [row, col] : [col, row];
      const kind = row === col ? '' : row < col ? 's' : 'o';
      const cell = svg('rect', { x: col + 0.04, y: row + 0.04, width: 0.92, height: 0.92, rx: big ? 0.08 : 0, style: `fill:${shade(w)}` });
      if (big) {
        const name = `${rankText(RANKS[hi])}${rankText(RANKS[lo])}${kind}`;
        const label = svg('text', { x: col + 0.5, y: row + 0.62, class: w > 0.55 ? 'claro' : '' });
        label.textContent = name;
        const title = svg('title');
        title.textContent = `${name}: ${percent(w)} respecto a su mano más probable`;
        cell.append(title);
        root.append(cell, label);
      } else {
        root.append(cell);
      }
    }
  }
  return root;
}

function showRange(rival) {
  openDialog(`Qué puede llevar ${rival.name || 'el rival'}`, el('div', { class: 'rango-grande' },
    rangeGrid(rival.grid, true),
    el('p', {}, 'Cuanto más oscura la casilla, más probable es esa mano por cómo ha jugado. En la diagonal están las parejas; por encima, las cartas del mismo palo (s); por debajo, las de distinto palo (o).')), { wide: true });
}

function rivals(decision) {
  // De quien aún no ha hecho nada no hay nada que enseñar: puede llevar cualquier cosa.
  const known = decision.opponents.filter((o) => o.width < 97 || o.style);
  const rest = decision.opponents.filter((o) => !known.includes(o)).map((o) => o.name || 'Rival');
  const list = rest.length > 1 ? `${rest.slice(0, -1).join(', ')} y ${rest.at(-1)}` : rest[0];
  return el('section', {}, el('h3', {}, 'Qué pueden llevar'),
    known.length ? el('ul', { class: 'rivales' }, known.map((o) => el('li', {},
      el('button', { type: 'button', 'aria-label': `Ver las manos posibles de ${o.name || 'este rival'}`, onclick: () => showRange(o) }, rangeGrid(o.grid)),
      el('div', {}, el('b', {}, o.name || 'Rival'),
        el('span', {}, o.width >= 97 ? 'Cualquier mano' : `El ${percent(Math.max(0.01, o.width / 100))} de las manos`),
        o.style ? el('span', { class: 'estilo' }, o.style[0].toUpperCase() + o.style.slice(1)) : null)))) : null,
    rest.length ? el('p', { class: 'comentario' }, `${list}: cualquier mano, todavía no ${rest.length > 1 ? 'han' : 'ha'} hecho nada.`) : null);
}

/**
 * Dibuja una decisión. `chosen` marca la jugada que acabó haciendo el usuario y `comment`
 * añade lo que le habría dicho Farol.
 */
export function renderDecision(root, decision, { chosen = null, comment = '', title = null } = {}) {
  const note = clarity(decision.choices);
  root.replaceChildren(
    el('header', {}, el('h2', {}, title || decision.label), comment || note ? el('p', { class: 'comentario' }, comment || note) : null),
    el('ul', { class: 'razones' }, decision.reasons.map((r) => el('li', {}, r))),
    meter(decision),
    options(decision, chosen),
    rivals(decision));
}

/** Compara lo que hizo el usuario con lo que habría hecho Farol. */
export function judge(decision, action) {
  const best = decision.choices.find((c) => c.best);
  const size = (a) => Number(a.slice(1));
  let mine = decision.choices.find((c) => c.action === action);
  if (!mine && action.startsWith('r')) {
    mine = decision.choices
      .filter((c) => c.action.startsWith('r'))
      .sort((a, b) => Math.abs(Math.log(size(a.action) / size(action))) - Math.abs(Math.log(size(b.action) / size(action))))[0];
  }
  if (!mine) return null;
  const loss = Math.max(0, best.ev_bb - mine.ev_bb);
  const sure = loss > Math.max(0.3, 2.5 * (best.error_bb + mine.error_bb) * 0.5);
  return {
    loss: sure ? loss : 0,
    same: mine === best,
    choice: mine.action,
    text: mine === best ? 'Has hecho lo mismo que habría hecho Farol.'
      : sure ? `Farol habría elegido «${best.label.toLowerCase()}»: ${signed(loss).slice(1)} ciegas más de media.`
        : 'Buena jugada: rinde casi lo mismo que la que habría elegido Farol.',
  };
}

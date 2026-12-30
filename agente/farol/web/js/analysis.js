// La hoja de análisis: qué haría Farol, por qué y con qué números. Mientras simula se actualiza en
// el sitio, sin volver a dibujarse, para que se vea cómo se van afinando las cifras.

import { card, RANKS, rankText } from './cards.js';
import { el, openDialog, percent, plural, signed, svg } from './util.js';

/** Las opciones van siempre en el orden de los botones: retirarse, pagar y subir de menos a más. */
const rank = (action) => ({ f: 0, x: 1, c: 1 })[action[0]] ?? 2 + Number(action.slice(1));
const byButton = (choices) => [...choices].sort((a, b) => rank(a.action) - rank(b.action));

/** Cada cuánto cambia la mano de ejemplo: más deprisa no daría tiempo a verla. */
const EXAMPLE_EVERY = 260;
const EXAMPLE_RIVALS = 3;

export class Analysis {
  #root; #compact; #shape = null; #parts = [];

  /** `compact` deja solo lo que se lee de un vistazo. */
  constructor(root, { compact = false } = {}) {
    this.#root = root;
    this.#compact = compact;
  }

  /** Quita el análisis y pone otra cosa en su lugar. */
  replace(...content) {
    this.#shape = null;
    this.#root.replaceChildren(...content);
  }

  /**
   * Enseña un resultado del motor. `busy` indica que aún se está simulando, `chosen` marca la jugada
   * que acabó haciendo el usuario y `comment` añade lo que le habría dicho Farol.
   */
  show(result, { title = result.label, comment = '', chosen = null, busy = false } = {}) {
    const shape = JSON.stringify([byButton(result.choices).map((c) => c.action), result.opponents.map((o) => o.seat), result.to_call > 0, result.example?.board.length]);
    if (shape !== this.#shape) {
      this.#shape = shape;
      const parts = this.#compact ? [heading, meter, options] : [heading, reasons, meter, options, example, rivals];
      this.#parts = parts.map((part) => part(result)).filter(Boolean);
      this.#root.replaceChildren(...this.#parts.map((p) => p.node));
    }
    for (const part of this.#parts) part.update(result, { title, comment, chosen, busy });
  }
}

// --- Partes. Cada una devuelve su nodo y cómo ponerlo al día ----------------------------------------

function heading() {
  const title = el('h2');
  const note = el('p', { class: 'comentario' });
  const count = el('p', { class: 'recuento' });
  return {
    node: el('header', {}, title, note, count),
    update(result, { title: text, comment, busy }) {
      title.textContent = text;
      const extra = comment || (busy ? '' : leaning(result) || clarity(result.choices));
      note.textContent = extra;
      note.hidden = !extra;
      count.textContent = busy
        ? `Estimación provisional · ${plural(result.samples, 'mano', 'manos')}; afinando`
        : !result.settled
          ? `Estimación con incertidumbre · ${plural(result.samples, 'mano simulada', 'manos simuladas')}`
          : `${plural(result.samples, 'mano simulada', 'manos simuladas')}`;
      count.classList.toggle('en-marcha', busy);
    },
  };
}

/** Qué se haría jugando estándar y cuánto se cede por la manera de jugar elegida. */
function leaning({ action, standard }) {
  if (!standard) return '';
  if (standard.action === action) return 'Igual que jugando estándar.';
  const what = `Estándar sería ${standard.label.toLowerCase()}.`;
  return standard.cost_bb < 0.05 ? `${what} Rinden casi lo mismo.` : `${what} Tranquilo: cedes ${signed(standard.cost_bb).replace('+', '')} ciegas de media.`;
}

/** Cómo de clara es la decisión, según la ventaja sobre la segunda opción. */
function clarity(choices) {
  const best = choices.find((c) => c.best);
  if (!best || choices.length < 2) return '';
  const gap = best.ev_bb - Math.max(...choices.filter((c) => !c.best).map((c) => c.ev_bb));
  if (gap < 0.3) return 'Va muy justo: la segunda opción rinde casi lo mismo.';
  return gap > 2 ? 'Lo tiene muy claro.' : '';
}

function reasons() {
  const list = el('ul', { class: 'razones' });
  return {
    node: list,
    update({ reasons: lines }) {
      if (list.children.length !== lines.length) list.replaceChildren(...lines.map(() => el('li')));
      lines.forEach((text, i) => { list.children[i].textContent = text; });
    },
  };
}

function meter({ to_call: toCall }) {
  const fill = el('span', { class: 'lleno' });
  const mark = toCall > 0 && el('span', { class: 'marca' });
  const bar = el('div', { class: 'medidor', role: 'img' }, fill, mark);
  const [win, need] = [el('b'), toCall > 0 && el('span')];
  return {
    node: el('section', {}, bar, el('p', { class: 'medidor-texto' }, win, need)),
    update({ equity, pot_odds: odds }) {
      fill.style.width = `${equity * 100}%`;
      win.textContent = `Ganas el ${percent(equity)}`;
      if (mark) {
        mark.style.left = `${odds * 100}%`;
        need.textContent = `Para pagar necesitas el ${percent(odds)}`;
      }
      bar.setAttribute('aria-label', `Ganas el ${percent(equity)} de las veces${mark ? ` y necesitas el ${percent(odds)}` : ''}`);
    },
  };
}

function options({ choices }) {
  if (!choices.length) return null;
  const rows = new Map(byButton(choices).map((c) => {
    const ui = {
      zero: el('span', { class: 'cero' }), value: el('span', { class: 'valor' }), margin: el('span', { class: 'margen' }),
      number: el('td', { class: 'numero' }),
      best: el('small', { class: 'recomendada-texto', hidden: true }, 'Recomendada'),
      mine: el('small', { hidden: true }, 'Tu jugada'),
    };
    ui.row = el('tr', {}, el('th', { scope: 'row' }, c.label, ui.best, ui.mine), el('td', { class: 'barra' }, ui.zero, ui.value, ui.margin), ui.number);
    return [c.action, ui];
  }));
  return {
    node: el('section', {}, el('h3', {}, 'Lo que gana cada opción, en ciegas'), el('table', { class: 'opciones' }, el('tbody', {}, [...rows.values()].map((r) => r.row)))),
    update({ choices: now }, { chosen }) {
      const values = now.map((c) => c.ev_bb);
      const top = Math.max(0.5, ...values);
      // Una opción desastrosa no debe aplastar a las demás: su barra se corta y el número lo dice todo.
      const floor = Math.max(Math.min(0, ...values), -1.2 * top);
      const at = (x) => ((Math.min(top, Math.max(floor, x)) - floor) / (top - floor)) * 100;
      const span = (node, from, to) => { node.style.left = `${at(from)}%`; node.style.width = `${at(to) - at(from)}%`; };
      for (const c of now) {
        const ui = rows.get(c.action);
        const error = 2 * c.error_bb;
        ui.row.classList.toggle('mejor', c.best);
        ui.best.hidden = !c.best;
        ui.mine.hidden = c.action !== chosen;
        ui.zero.style.left = `${at(0)}%`;
        ui.value.classList.toggle('pierde', c.ev_bb < 0);
        span(ui.value, Math.min(0, c.ev_bb), Math.max(0, c.ev_bb));
        span(ui.margin, c.ev_bb - error, c.ev_bb + error);
        ui.margin.hidden = !error || c.ev_bb < floor;
        ui.number.textContent = signed(c.ev_bb);
        ui.number.title = error ? `Margen de error: ±${signed(error).slice(1)}` : 'Retirarse es el punto de partida';
      }
    },
  };
}

/** Una de las manos que se están simulando, para que se vea de dónde salen los números. */
function example(first) {
  if (!first.example) return null;
  const names = new Map(first.opponents.map((o) => [o.seat, o.name || 'Rival']));
  const deal = el('div', { class: 'reparto' });
  let last = 0;
  return {
    node: el('section', {}, el('h3', {}, 'Una de esas manos'), deal),
    update({ example: now }, { busy }) {
      if (!now || (busy && performance.now() - last < EXAMPLE_EVERY)) return;
      last = performance.now();
      const hand = (who, cards) => el('div', {}, el('span', {}, who), el('span', { class: 'cartas' }, cards.map((c) => card(c, 'pequena mini'))));
      const shown = now.cards.slice(0, EXAMPLE_RIVALS).map((c) => hand(names.get(c.seat), c.cards));
      const more = now.cards.length - EXAMPLE_RIVALS;
      const end = now.shared_by === 0 ? 'Pierdes' : now.shared_by === 1 ? 'Ganas' : 'Repartes';
      deal.replaceChildren(...[...shown, more > 0 && el('p', { class: 'comentario' }, `y ${plural(more, 'rival más', 'rivales más')}`),
        now.board.length > 0 && hand('Salen', now.board), el('b', { class: now.shared_by ? 'gana' : 'pierde' }, end)].filter(Boolean));
    },
  };
}

function rivals() {
  const box = el('section', {}, el('h3', {}, 'Qué pueden llevar'));
  let drawn = null;
  return {
    node: box,
    update({ opponents }) {
      // Los rangos no cambian mientras se simula: solo se dibujan otra vez si alguien ha hecho algo.
      const key = JSON.stringify(opponents);
      if (key === drawn) return;
      drawn = key;
      // De quien aún no ha hecho nada no hay nada que enseñar: puede llevar cualquier cosa.
      const known = opponents.filter((o) => o.width < 97 || o.style);
      const rest = opponents.filter((o) => !known.includes(o)).map((o) => o.name || 'Rival');
      const list = rest.length > 1 ? `${rest.slice(0, -1).join(', ')} y ${rest.at(-1)}` : rest[0];
      box.replaceChildren(...[box.firstChild,
        known.length && el('ul', { class: 'rivales' }, known.map((o) => el('li', {},
          el('button', { type: 'button', 'aria-label': `Ver las manos posibles de ${o.name || 'este rival'}`, onclick: () => showRange(o) }, rangeGrid(o.grid)),
          el('div', {}, el('b', {}, o.name || 'Rival'),
            el('span', {}, o.width >= 97 ? 'Cualquier mano' : `El ${percent(Math.max(0.01, o.width / 100))} de las manos`),
            o.style ? el('span', { class: 'estilo' }, o.style[0].toUpperCase() + o.style.slice(1)) : null)))),
        rest.length && el('p', { class: 'comentario' }, `${list}: cualquier mano, todavía no ${rest.length > 1 ? 'han' : 'ha'} hecho nada.`)].filter(Boolean));
    },
  };
}

// --- Rangos ------------------------------------------------------------------------------------------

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

// --- Comparar con lo que hizo el usuario ------------------------------------------------------------

/** Compara la jugada del usuario con la que habría hecho Farol. */
export function judge(result, action) {
  const best = result.choices.find((c) => c.best);
  const size = (a) => Number(a.slice(1));
  let mine = result.choices.find((c) => c.action === action);
  if (!mine && action.startsWith('r')) {
    mine = result.choices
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

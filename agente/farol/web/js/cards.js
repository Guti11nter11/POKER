// Dibujo de los naipes y cuadro para elegirlos.

import { el, icon, openDialog } from './util.js';

export const RANKS = [...'AKQJT98765432'];
export const SUITS = [
  { code: 's', icon: 'i-picas', name: 'picas' },
  { code: 'h', icon: 'i-corazones', name: 'corazones' },
  { code: 'c', icon: 'i-treboles', name: 'tréboles' },
  { code: 'd', icon: 'i-diamantes', name: 'diamantes' },
];
const NAMES = {
  A: 'as', K: 'rey', Q: 'reina', J: 'jota', T: 'diez', 9: 'nueve', 8: 'ocho', 7: 'siete', 6: 'seis', 5: 'cinco', 4: 'cuatro', 3: 'tres', 2: 'dos',
};

export const suitOf = (card) => SUITS.find((s) => s.code === card[1]);
export const rankText = (rank) => (rank === 'T' ? '10' : rank);
export const cardName = (card) => `${NAMES[card[0]]} de ${suitOf(card).name}`;

/** Naipe boca arriba (`'As'`), boca abajo (`'??'`) o hueco (`null`). */
export function card(code, cls = '') {
  if (!code) return el('span', { class: `carta hueco ${cls}`, 'aria-hidden': 'true' });
  if (code === '??') return el('span', { class: `carta dorso ${cls}`, role: 'img', 'aria-label': 'carta tapada' });
  const suit = suitOf(code);
  return el('span', { class: `carta ${cls}`, 'data-palo': suit.code, role: 'img', 'aria-label': cardName(code) },
    el('b', { class: code[0] === 'T' ? 'diez' : '' }, rankText(code[0])), icon(suit.icon, 'palo'), icon(suit.icon, 'grande'));
}

/** Cambia el contenido de un contenedor de cartas solo si es distinto. Devuelve las que son nuevas. */
export function setCards(box, codes, cls = '') {
  const before = (box.dataset.cartas || '').split(',');
  const now = codes.map((c) => c || '');
  if (box.dataset.cartas === now.join(',') && box.children.length === codes.length) return [];
  box.dataset.cartas = now.join(',');
  const nodes = codes.map((c, i) => (before[i] === now[i] && box.children[i]) || card(c, cls));
  const fresh = nodes.filter((n, i) => before[i] !== now[i] && codes[i]);
  box.replaceChildren(...nodes);
  return fresh;
}

/**
 * Pide `count` cartas en dos toques cada una: valor y palo.
 * Devuelve la lista elegida, o `null` si se cierra sin terminar.
 */
export function pickCards({ title, count, current = [], taken = [] }) {
  return new Promise((done) => {
    const picked = Array.from({ length: count }, (_, i) => current[i] || null);
    let at = picked.indexOf(null) === -1 ? 0 : picked.indexOf(null);
    let rank = null;
    let result = null;

    const slots = el('div', { class: 'elegidas' });
    const ranks = el('div', { class: 'valores', role: 'group', 'aria-label': 'Valor' });
    const suits = el('div', { class: 'palos', role: 'group', 'aria-label': 'Palo' });
    const hint = el('p', { class: 'pista', 'aria-live': 'polite' });
    const used = () => new Set([...taken, ...picked.filter((c, i) => c && i !== at)]);

    const draw = () => {
      slots.replaceChildren(...picked.map((c, i) => el('button', {
        type: 'button', class: 'elegida', 'aria-pressed': String(i === at), 'aria-label': c ? `Cambiar ${cardName(c)}` : `Carta ${i + 1}`,
        onclick: () => { at = i; rank = null; draw(); },
      }, card(c))));
      const busy = used();
      ranks.replaceChildren(...RANKS.map((r) => el('button', {
        type: 'button', 'aria-pressed': String(r === rank), 'aria-label': NAMES[r],
        disabled: SUITS.every((s) => busy.has(r + s.code)),
        onclick: () => { rank = r; draw(); },
      }, rankText(r))));
      suits.replaceChildren(...SUITS.map((s) => el('button', {
        type: 'button', 'data-palo': s.code, 'aria-label': s.name, disabled: !rank || busy.has(rank + s.code),
        onclick: () => {
          picked[at] = rank + s.code;
          rank = null;
          const next = picked.indexOf(null);
          if (next === -1) {
            result = picked;
            dialog.close();
          } else {
            at = next;
            draw();
          }
        },
      }, icon(s.icon))));
      hint.textContent = rank ? `¿De qué palo es ${rank === 'A' ? 'el as' : `la carta (${rankText(rank)})`}?` : 'Toca el valor de la carta.';
    };
    draw();
    const dialog = openDialog(title, el('div', { class: 'elegir' }, slots, hint, ranks, suits));
    dialog.addEventListener('close', () => done(result));
  });
}

// La mesa: dibuja una escena (asientos, apuestas, cartas comunes) y mueve la luz a quien tiene el turno.
//
// La escena siempre se describe entera y aquí se decide qué cambia, así que valen los mismos dibujos
// para la práctica, el consejero y lo que ve el piloto automático.

import { card, setCards } from './cards.js';
import { calm, el, icon, money } from './util.js';

const NARROW = 620;

export class Table {
  #root;
  #light = el('div', { class: 'luz', 'aria-hidden': 'true' });
  #seats = el('div', { class: 'asientos' });
  #bets = el('div', { class: 'apuestas', 'aria-hidden': 'true' });
  #pot = el('p', { class: 'bote' });
  #board;
  #hero;
  #dealer = el('span', { class: 'repartidor', 'aria-label': 'Reparte' }, 'D');
  #scene = null;
  #places = [];
  #onSeat;

  /** `onSeat(i)`, `onBoard()` y `onHole()` hacen que esas partes se puedan pulsar. */
  constructor(root, { onSeat = null, onBoard = null, onHole = null } = {}) {
    this.#root = root;
    this.#onSeat = onSeat;
    this.#board = el(onBoard ? 'button' : 'div', { class: 'comunes', ...(onBoard && { type: 'button', onclick: onBoard, 'aria-label': 'Cartas de la mesa' }) });
    const cards = el(onHole ? 'button' : 'div', { class: 'cartas', ...(onHole && { type: 'button', onclick: onHole, 'aria-label': 'Tus cartas' }) });
    this.#hero = {
      cards,
      name: el('span', { class: 'nombre' }),
      stack: el('span', { class: 'fichas' }),
      made: el('p', { class: 'jugada' }),
      note: el('p', { class: 'nota' }),
    };
    this.#hero.box = el('div', { class: 'heroe' },
      el('div', { class: 'placa' }, this.#hero.name, this.#hero.stack), cards, el('div', { class: 'dice' }, this.#hero.made, this.#hero.note));
    root.classList.add('tapete');
    root.append(this.#light, this.#seats, this.#bets, el('div', { class: 'centro' }, this.#pot, this.#board), this.#hero.box, this.#dealer);
    new ResizeObserver(() => this.#scene && this.render(this.#scene)).observe(root);
  }

  /** Reparte a los rivales por el borde de la mesa, en el sentido de las agujas del reloj desde la izquierda del héroe. */
  #layout(count, width, height) {
    const narrow = width < NARROW;
    const [mx, top] = narrow ? [50, 40] : [82, 56];
    const bottom = height * (narrow ? 0.5 : 0.62);
    const side = bottom - top;
    const across = width - 2 * mx;
    const step = (2 * side + across) / count;
    return Array.from({ length: count }, (_, i) => {
      const t = (i + 0.5) * step;
      if (t < side) return { x: mx, y: bottom - t, dx: narrow ? 62 : 104, dy: 0 };
      if (t < side + across) {
        const x = mx + t - side;
        // Con poca altura, la apuesta de quien está justo encima del bote se aparta para no taparlo.
        const low = !narrow && height < 560 && Math.abs(x - width / 2) < 90;
        return { x, y: top, dx: low ? 92 : 0, dy: narrow ? 72 : 90 };
      }
      return { x: width - mx, y: top + t - side - across, dx: narrow ? -62 : -104, dy: 0 };
    });
  }

  render(scene) {
    const { width, height } = this.#root.getBoundingClientRect();
    const before = this.#scene;
    this.#scene = scene;
    const rivals = scene.seats.slice(1);
    this.#places = this.#layout(rivals.length, width, height);
    this.#root.classList.toggle('muchos', rivals.length > 6);

    while (this.#seats.children.length > rivals.length) this.#seats.lastChild.remove();
    while (this.#seats.children.length < rivals.length) this.#seats.append(this.#makeSeat(this.#seats.children.length + 1));
    rivals.forEach((seat, i) => this.#drawSeat(this.#seats.children[i], seat, this.#places[i], scene.turn === i + 1));

    this.#drawBets(scene, before);
    this.#drawHero(scene.seats[0], scene);
    this.#pot.textContent = scene.message || (scene.pot > 0 ? `Bote ${money(scene.pot)}` : '');
    this.#pot.classList.toggle('mensaje', Boolean(scene.message));
    const fresh = setCards(this.#board, Array.from({ length: 5 }, (_, i) => scene.board[i] || null));
    fresh.forEach((node, i) => animate(node, [{ transform: 'translateY(-30px) rotate(-6deg)', opacity: 0 }, {}], 260, i * 90));
    this.#moveDealer(scene);
    this.#moveLight(scene.turn);
  }

  #makeSeat(index) {
    const tag = this.#onSeat ? 'button' : 'div';
    const seat = el(tag, { class: 'asiento', ...(this.#onSeat && { type: 'button', onclick: () => this.#onSeat(index) }) },
      el('span', { class: 'mano' }),
      el('span', { class: 'placa' }, el('span', { class: 'nombre' }), el('span', { class: 'fichas' })),
      el('span', { class: 'nota' }));
    return seat;
  }

  #drawSeat(node, seat, place, active) {
    node.style.left = `${place.x}px`;
    node.style.top = `${place.y}px`;
    node.classList.toggle('turno', active);
    node.classList.toggle('fuera', Boolean(seat.folded));
    node.classList.toggle('gana', seat.won > 0);
    const [hand, plate, note] = node.children;
    const cards = seat.folded ? [] : seat.cards || ['??', '??'];
    const fresh = setCards(hand, cards, 'pequena');
    fresh.forEach((c, i) => animate(c, [{ transform: 'translateY(24px)', opacity: 0 }, {}], 200, i * 60));
    plate.children[0].textContent = seat.name;
    plate.children[1].textContent = seat.allIn ? 'All-in' : money(seat.stack);
    note.textContent = seat.won > 0 ? `+${money(seat.won)}` : seat.note || '';
    const label = [seat.name, seat.folded ? 'retirado' : `${money(seat.stack)} fichas`, seat.bet ? `ha puesto ${money(seat.bet)}` : '', seat.made || ''];
    node.setAttribute('aria-label', label.filter(Boolean).join(', '));
    if (!this.#onSeat) node.setAttribute('role', 'group');
  }

  #drawHero(seat, scene) {
    const { cards, name, stack, made, note, box } = this.#hero;
    const fresh = setCards(cards, seat.cards || [null, null], 'mayor');
    fresh.forEach((c, i) => animate(c, [{ transform: 'translateY(40px) rotate(8deg)', opacity: 0 }, {}], 280, i * 90));
    box.classList.toggle('turno', scene.turn === 0);
    box.classList.toggle('fuera', Boolean(seat.folded));
    box.classList.toggle('gana', seat.won > 0);
    name.textContent = seat.name;
    stack.textContent = seat.allIn ? 'All-in' : money(seat.stack);
    made.textContent = seat.made || '';
    note.textContent = seat.won > 0 ? `+${money(seat.won)}` : seat.note || '';
  }

  /** Las apuestas se quedan delante de cada uno y, al acabar la ronda, vuelan al bote. */
  #drawBets(scene, before) {
    const { width, height } = this.#root.getBoundingClientRect();
    const narrow = width < NARROW;
    const spot = (i) => {
      if (i === 0) return { x: width / 2, y: height - (narrow ? 130 : 170) };
      const p = this.#places[i - 1];
      return { x: p.x + p.dx, y: p.y + p.dy };
    };
    const old = new Map([...this.#bets.children].filter((n) => !n.dataset.sale).map((n) => [Number(n.dataset.asiento), n]));
    scene.seats.forEach((seat, i) => {
      let node = old.get(i);
      if (!(seat.bet > 0)) {
        if (node) this.#collect(node, before && scene.pot > 0);
        return;
      }
      const { x, y } = spot(i);
      const amount = money(seat.bet);
      if (!node) {
        node = el('span', { class: 'apuesta', 'data-asiento': i }, icon('i-ficha'), el('b'));
        this.#bets.append(node);
        const from = i === 0 ? { x: width / 2, y: height - 60 } : this.#places[i - 1];
        animate(node, [{ translate: `${from.x - x}px ${from.y - y}px`, opacity: 0.2 }, {}], 220);
      }
      node.style.left = `${x}px`;
      node.style.top = `${y}px`;
      node.lastChild.textContent = amount;
    });
    for (const [i, node] of old) if (i >= scene.seats.length) node.remove();
  }

  #collect(node, toPot) {
    if (!toPot || calm()) return node.remove();
    node.dataset.sale = '1';
    const a = node.getBoundingClientRect();
    const b = this.#pot.getBoundingClientRect();
    const move = `${b.left + b.width / 2 - a.left - a.width / 2}px ${b.top - a.top}px`;
    animate(node, [{}, { translate: move, opacity: 0 }], 320).finished.finally(() => node.remove());
  }

  #moveDealer(scene) {
    const i = scene.seats.findIndex((s) => s.dealer);
    this.#dealer.hidden = i < 0;
    if (i < 0) return;
    const { width, height } = this.#root.getBoundingClientRect();
    const narrow = width < NARROW;
    const p = i === 0 ? { x: width / 2 - (narrow ? 96 : 128), y: height - (narrow ? 104 : 128) } : { x: this.#places[i - 1].x + (narrow ? 34 : 56), y: this.#places[i - 1].y - (narrow ? 14 : 18) };
    this.#dealer.style.translate = `${p.x}px ${p.y}px`;
  }

  #moveLight(turn) {
    const { width, height } = this.#root.getBoundingClientRect();
    const p = turn > 0 ? this.#places[turn - 1] : { x: width / 2, y: turn === 0 ? height - 60 : height * 0.55 };
    this.#light.style.translate = `${p.x}px ${p.y}px`;
    this.#light.classList.toggle('reposo', turn === null || turn === undefined);
  }
}

function animate(node, frames, duration, delay = 0) {
  if (calm()) return { finished: Promise.resolve() };
  return node.animate(frames, { duration, delay, easing: 'cubic-bezier(.2,.7,.2,1)', fill: 'backwards' });
}

export { card };

// Barra de acciones: retirarse, pasar o pagar, y apostar o subir con la cantidad que se elija.

import { el, money, parseNumber } from './util.js';

const PRESETS = [[1 / 3, '1/3'], [1 / 2, '1/2'], [1, 'Bote']];

export class ActionBar {
  #root;
  #resolve = null;
  #set = null;

  constructor(root) {
    this.#root = root;
  }

  /** Muestra las opciones legales y espera la elegida: `f`, `x`, `c` o `r<cantidad>`. */
  ask(view, step) {
    this.clear();
    return new Promise((done) => {
      this.#resolve = done;
      this.#draw(view, step);
    });
  }

  /** Responde por el usuario (por ejemplo, si enciende el Farol mientras se le espera). */
  answer(action) {
    const done = this.#resolve;
    this.clear();
    done?.(action);
  }

  /** Señala la jugada recomendada y, si es una subida, deja puesta su cantidad. */
  suggest(action) {
    const cls = { f: 'retirarse', x: 'pagar', c: 'pagar', r: 'subir' }[action[0]];
    this.#root.querySelector(`.${cls}`)?.classList.add('recomendada');
    if (action[0] === 'r') this.#set?.(Number(action.slice(1)));
  }

  clear() {
    this.#resolve = null;
    this.#set = null;
    this.#root.replaceChildren();
  }

  #draw(view, step) {
    const { to_call: toCall, min_raise: min, max_raise: max } = view.legal;
    const me = view.players[view.to_act];
    const current = Math.max(...view.players.map((p) => p.bet));
    const button = (cls, text, action) => el('button', { type: 'button', class: `accion ${cls}`, onclick: () => this.answer(action()) }, text);
    const main = el('div', { class: 'principales' });
    if (toCall > 0) main.append(button('retirarse', 'Retirarse', () => 'f'));
    main.append(toCall > 0
      ? button('pagar', toCall >= me.stack ? `Pagar all-in (${money(toCall)})` : `Pagar ${money(toCall)}`, () => 'c')
      : button('pagar', 'Pasar', () => 'x'));
    this.#root.append(main);
    if (min === null) return;

    const round = (x) => (x >= max ? max : Math.min(max, Math.max(min, Math.round(x / step) * step)));
    let amount = round(current + (view.pot + toCall) * (view.street === 'preflop' ? 0.9 : 0.6));
    // El control avanza en proporción: fino en las cantidades pequeñas y rápido en las grandes.
    const toSlider = (x) => (max === min ? 1000 : Math.round((1000 * Math.log(x / min)) / Math.log(max / min)));
    const fromSlider = (v) => (Number(v) >= 1000 ? max : min * (max / min) ** (v / 1000));
    const raise = button('subir', '', () => `r${amount}`);
    const slider = el('input', { type: 'range', min: '0', max: '1000', id: 'cantidad', 'aria-label': 'Cantidad' });
    const typed = el('input', { type: 'text', inputmode: 'decimal', id: 'cantidad-exacta', 'aria-label': 'Cantidad exacta' });
    const set = (x, source) => {
      amount = round(x);
      raise.textContent = amount >= max ? `All-in (${money(max)})` : `${current > 0 ? 'Subir a' : 'Apostar'} ${money(amount)}`;
      if (source !== slider) slider.value = toSlider(amount);
      if (source !== typed) typed.value = money(amount);
      slider.setAttribute('aria-valuetext', money(amount));
    };
    slider.addEventListener('input', () => set(fromSlider(slider.value), slider));
    typed.addEventListener('input', () => {
      const x = parseNumber(typed.value);
      if (x !== null) set(x, typed);
    });
    typed.addEventListener('change', () => set(amount));
    typed.addEventListener('keydown', (e) => e.key === 'Enter' && this.answer(`r${amount}`));
    const quick = PRESETS
      .map(([f, name]) => [round(current + f * (view.pot + toCall)), name])
      .filter(([x], i, all) => x > min && x < max && all.findIndex((y) => y[0] === x) === i)
      .concat([[max, 'All-in']]);
    main.append(raise);
    this.#root.append(el('div', { class: 'cuanto' }, slider, typed,
      el('div', { class: 'atajos' }, quick.map(([x, name]) => el('button', { type: 'button', onclick: () => set(x) }, name)))));
    set(amount);
    this.#set = set;
  }
}

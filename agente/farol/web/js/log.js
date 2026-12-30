// Relato de la mano, para poder repasarla y para quien usa lector de pantalla.

import { el } from './util.js';

export class Log {
  #root;
  #live;

  constructor(root, live) {
    this.#root = root;
    this.#live = live;
  }

  clear() {
    this.#root.replaceChildren();
  }

  heading(text) {
    this.#root.append(el('li', { class: 'ronda' }, text));
  }

  add(text) {
    this.#root.append(el('li', {}, text));
    if (this.#live) this.#live.textContent = text;
  }
}

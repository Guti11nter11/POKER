// Cliente del cerebro: cada petición es una promesa que resuelve el hilo de `brain-worker.js`.

import { randomSeed } from './util.js';

export class Brain {
  #worker = new Worker(new URL('./brain-worker.js', import.meta.url));
  #pending = new Map();
  #next = 1;

  /** `onProgress` recibe los bytes descargados mientras se carga la estrategia. */
  constructor(onProgress = () => {}) {
    this.ready = new Promise((done, fail) => {
      this.#worker.onmessage = ({ data }) => {
        if (data.progress) onProgress(data.progress);
        else if (data.ready) done();
        else if (data.failed) fail(new Error(data.failed));
        else this.#settle(data);
      };
      this.#worker.onerror = (e) => fail(new Error(e.message || 'el navegador no puede arrancar el cerebro'));
    });
  }

  #settle({ id, ok, error }) {
    const waiting = this.#pending.get(id);
    this.#pending.delete(id);
    if (error !== undefined) waiting?.fail(new Error(error));
    else waiting?.done(ok);
  }

  call(op, args = {}) {
    const id = this.#next++;
    return new Promise((done, fail) => {
      this.#pending.set(id, { done, fail });
      this.#worker.postMessage({ id, op, args });
    });
  }

  view(hand) {
    return this.call('view', { hand });
  }

  decide(hand, { samples = 12000, ranges = true, raises } = {}) {
    return this.call('decide', { hand, opts: { samples, ranges, raises, seed: randomSeed() } });
  }

  deal(players) {
    return this.call('deal', { players, seed: randomSeed() });
  }
}

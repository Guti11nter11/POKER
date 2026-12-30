// Cliente del cerebro: cada petición es una promesa que resuelve el hilo de `brain-worker.js`.

import { style } from './style.js';
import { randomSeed, wait } from './util.js';

/** Lo que dura cada tanda de simulaciones y cada cuánto se enseñan, en milisegundos. */
const SLICE = 55;
const FRAME = 90;
/** Más allá, las cifras ya no cambian. */
const MAX_SAMPLES = 400000;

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

  /**
   * Piensa en directo: simula por tandas durante `time` milisegundos y pasa cada resultado, cada vez más
   * fino, a `onUpdate`. Devuelve el último. Si `signal` se cancela, lo deja donde esté.
   */
  async think(hand, { time = 2500, onUpdate = () => {}, signal, raises } = {}) {
    const start = performance.now();
    let samples = 4000;
    for (;;) {
      const before = performance.now();
      const result = await this.call('think', { hand, opts: { samples, raises, ranges: true, more: true, seed: randomSeed(), ...style.options() } });
      const now = performance.now();
      if (signal?.aborted || now - start >= time || result.samples >= MAX_SAMPLES) return result;
      onUpdate(result);
      // Tandas de unas centésimas: la página se refresca a menudo y el ordenador respira entre medias.
      samples = Math.min(20000, Math.max(1000, Math.round((samples * SLICE) / (now - before + 1) / 250) * 250));
      await wait(Math.max(0, FRAME - (now - before)));
    }
  }

  deal(players) {
    return this.call('deal', { players, seed: randomSeed() });
  }
}

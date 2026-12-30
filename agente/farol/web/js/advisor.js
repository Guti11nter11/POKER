// «A mano»: la partida va en otro sitio y aquí se pone la mesa tal como se ve. Sirve cuando Farol no
// puede mirar la pantalla.
//
// Solo hay que decir quién se ha retirado y cuánto han apostado los demás. El motor reconstruye
// con eso la mano completa (operación `catch_up`), así que lo que cada uno hizo en rondas
// anteriores también cuenta.

import { ActionBar } from './actions.js';
import { style, styleBar } from './style.js';
import { Analysis } from './analysis.js';
import { pickCards } from './cards.js';
import { $, el, money, openDialog, parseNumber, store } from './util.js';

const STREETS = ['Antes del flop', 'Flop', 'Turn', 'River'];
const NEXT = ['Sale el flop', 'Sale el turn', 'Sale el river'];
const BOARD = [0, 3, 4, 5];
const DEFAULTS = { players: 6, sb: 1, bb: 2, stack: 200, dealer: 0, people: [] };
const NAMES = ['Tú', 'Jugador 2', 'Jugador 3', 'Jugador 4', 'Jugador 5', 'Jugador 6', 'Jugador 7', 'Jugador 8', 'Jugador 9'];

export class Advisor {
  #brain; #table; #ui; #bar; #sheet;
  #setup;
  #mode = 'fold';
  #state = null;
  #undo = [];
  #busy = false;

  constructor(root, brain, makeTable) {
    this.#brain = brain;
    this.#ui = {
      guide: $('.guia', root), actions: $('.acciones', root), modes: $('.modos', root), main: $('.paso', root),
      undo: $('.deshacer', root), fresh: $('.nueva', root), settings: $('.ajustes', root), thinking: $('.pensar', root),
    };
    $('.mandos', root).append(styleBar());
    style.watch(() => { if (this.#state?.decision) this.#guard(() => this.#rethink()); });
    this.#bar = new ActionBar(this.#ui.actions);
    this.#sheet = new Analysis(this.#ui.thinking);
    this.#table = makeTable($('.mesa', root), {
      onSeat: (i) => this.#touchSeat(i), onBoard: () => this.#touchBoard(), onHole: () => this.#pickHole(),
    });
    this.#setup = { ...DEFAULTS, ...store.get('consejero', {}) };
    for (const b of this.#ui.modes.children) {
      b.addEventListener('click', () => { this.#mode = b.dataset.modo; this.#draw(); });
    }
    this.#ui.main.addEventListener('click', () => this.#guard(() => this.#step().run()));
    this.#ui.undo.addEventListener('click', () => this.#goBack());
    this.#ui.fresh.addEventListener('click', () => this.#guard(() => this.#endHand()));
    this.#ui.settings.addEventListener('click', () => this.#openSettings());
  }

  /** Al enseñar la pestaña por primera vez se prepara una mano. */
  setActive(active) {
    if (active && !this.#state) this.#guard(() => this.#newHand());
  }

  get rivals() {
    return this.#setup.people.slice(1, this.#setup.players);
  }

  forgetRivals() {
    for (const p of this.#setup.people) if (p) { delete p.profile; delete p.label; }
    store.set('consejero', this.#setup);
  }

  async #guard(action) {
    if (this.#busy) return;
    this.#busy = true;
    try {
      await action();
    } catch (error) {
      this.#say(`${error.message[0].toUpperCase()}${error.message.slice(1)}.`, true);
    } finally {
      this.#busy = false;
    }
  }

  // --- Estado de la mano ------------------------------------------------------------------------

  #person(i) {
    this.#setup.people[i] ||= {};
    const p = this.#setup.people[i];
    p.name ||= NAMES[i];
    if (!(p.stack > 0)) p.stack = this.#setup.stack;
    return p;
  }

  async #newHand() {
    const { players, sb, bb, dealer } = this.#setup;
    const people = Array.from({ length: players }, (_, i) => this.#person(i));
    const hand = {
      players: people.map((p) => ({ name: p.name, stack: p.stack, profile: p.profile })),
      button: dealer % players, sb, bb, hero: 0, board: [], actions: [],
    };
    const view = await this.#brain.view(hand);
    this.#state = { hand, street: 0, folded: Array(players).fill(false), bets: view.players.map((p) => p.bet), hole: [], board: [], before: 0, paidBefore: Array(players).fill(0), acted: false, decision: null, over: false };
    this.#undo = [];
    this.#mode = 'fold';
    this.#bar.clear();
    this.#sheet.replace(el('header', {}, el('h2', {}, 'Cuéntale la mano')),
      el('ul', { class: 'razones pasos' }, ['Elige tus dos cartas.', 'Marca quién se ha retirado y quién ha subido.', 'Pregunta qué hacer. Luego di qué has hecho y sigue con la carta siguiente.'].map((t) => el('li', {}, t))));
    this.#draw();
  }

  #save() {
    this.#undo.push(JSON.stringify(this.#state));
    if (this.#undo.length > 60) this.#undo.shift();
  }

  #change(edit) {
    this.#save();
    edit(this.#state);
    this.#state.decision = null;
    this.#bar.clear();
    this.#draw();
  }

  #goBack() {
    const last = this.#undo.pop();
    if (!last) return;
    this.#state = JSON.parse(last);
    this.#bar.clear();
    this.#draw();
  }

  /** Fichas con las que cada uno empezó esta ronda. */
  #left(i) {
    const { hand, paidBefore } = this.#state;
    return Math.max(0, hand.players[i].stack - paidBefore[i]);
  }

  async #touchBoard() {
    const { street, board } = this.#state;
    if (street === 0) return this.#say('Las cartas de la mesa se ponen al salir el flop.');
    const count = BOARD[street];
    const cards = await pickCards({ title: 'Cartas de la mesa', count, current: board, taken: this.#state.hole });
    if (cards) this.#change((s) => { s.board = cards; });
  }

  async #pickHole() {
    const cards = await pickCards({ title: 'Tus cartas', count: 2, current: this.#state.hole, taken: this.#state.board });
    if (cards) this.#change((s) => { s.hole = cards; });
  }

  #touchSeat(i) {
    if (!this.#state || this.#state.over) return;
    if (this.#mode === 'fold') this.#change((s) => { s.folded[i] = !s.folded[i]; });
    else if (this.#mode === 'bet') this.#askBet(i);
    else this.#editSeat(i);
  }

  #askBet(i) {
    const { bets, before } = this.#state;
    const { bb } = this.#setup;
    const top = Math.max(...bets);
    const pot = before + bets.reduce((a, b) => a + b, 0);
    const max = this.#left(i);
    const name = this.#person(i).name;
    const sizes = this.#state.street === 0 || top > 0
      ? [[top, `Iguala ${money(top)}`], [2 * top], [2.5 * top], [3 * top], [4 * top]]
      : [[0, 'Nada'], [bb], [pot / 3], [pot / 2], [(2 * pot) / 3], [pot]];
    const set = (x) => { this.#change((s) => { s.bets[i] = Math.min(x, max); s.folded[i] = false; }); dialog.close(); };
    const step = bb % 2 === 0 ? 1 : bb / 2;
    const quick = sizes.map(([x, text]) => [Math.round(x / step) * step, text]).filter(([x], k, all) => x <= max && all.findIndex((y) => y[0] === x) === k);
    const input = el('input', { type: 'text', inputmode: 'decimal', id: 'apuesta-exacta', value: bets[i] ? money(bets[i]) : '' });
    const form = el('form', { class: 'formulario', onsubmit: (e) => { e.preventDefault(); const x = parseNumber(input.value); if (x !== null) set(x); } },
      el('div', { class: 'opciones-rapidas' }, quick.map(([x, text]) => el('button', { type: 'button', class: 'secundario', onclick: () => set(x) }, text || money(x))),
        el('button', { type: 'button', class: 'secundario', onclick: () => set(max) }, `All-in (${money(max)})`)),
      el('label', { for: 'apuesta-exacta' }, 'Otra cantidad, en total en esta ronda', input),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, 'Poner esta cantidad')));
    const dialog = openDialog(`¿Cuánto ha puesto ${name}?`, form);
  }

  #editSeat(i) {
    const p = this.#person(i);
    const name = el('input', { type: 'text', id: 'dato-nombre', value: p.name, maxlength: '14' });
    const stack = el('input', { type: 'text', inputmode: 'decimal', id: 'dato-fichas', value: money(this.#state.hand.players[i].stack) });
    const dealer = el('input', { type: 'checkbox', id: 'dato-reparte', checked: this.#state.hand.button === i });
    const form = el('form', { class: 'formulario', method: 'dialog' },
      i ? el('label', { for: 'dato-nombre' }, 'Nombre', name) : null,
      el('label', { for: 'dato-fichas' }, 'Fichas al empezar la mano', stack),
      el('label', { class: 'casilla', for: 'dato-reparte' }, dealer, el('span', {}, 'Reparte en esta mano (lleva la D)')),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, 'Guardar')));
    openDialog(i ? p.name : 'Tus datos', form);
    form.addEventListener('submit', () => this.#guard(async () => {
      p.name = name.value.trim() || p.name;
      p.stack = parseNumber(stack.value) || p.stack;
      if (dealer.checked) this.#setup.dealer = i;
      store.set('consejero', this.#setup);
      const fresh = this.#state.street === 0 && !this.#state.acted;
      if (!fresh) return this.#change((s) => { s.hand.players[i].name = p.name; s.hand.players[i].stack = p.stack; });
      // La mano acaba de empezar: se rehace con los datos nuevos sin perder las cartas.
      const { hole } = this.#state;
      await this.#newHand();
      this.#state.hole = hole;
      this.#draw();
      return undefined;
    }));
  }

  // --- Pasos ------------------------------------------------------------------------------------

  /** Qué toca ahora: es el botón grande. */
  #step() {
    const s = this.#state;
    if (s.over) return { text: 'Mano nueva', run: () => this.#endHand() };
    if (s.hole.length < 2) return { text: 'Elegir mis cartas', run: () => this.#pickHole() };
    if (s.folded.slice(1).every(Boolean)) return { text: 'Todos se han retirado: mano nueva', run: () => this.#endHand([0]) };
    if (s.decision) return null;
    const behind = Math.max(...s.bets) > s.bets[0] && this.#left(0) > s.bets[0];
    if (!s.acted || behind) return { text: '¿Qué hago?', run: () => this.#ask() };
    if (s.street < 3) return { text: NEXT[s.street], run: () => this.#nextStreet() };
    return { text: 'Mano nueva', run: () => this.#endHand() };
  }

  /** Mano completa hasta ahora, deducida de lo que hay marcado en la mesa. */
  async #rebuild(toAct, board = this.#state.board, bets = this.#state.bets) {
    const s = this.#state;
    const hand = { ...s.hand, players: s.hand.players.map((p, i) => (i ? p : { ...p, cards: s.hole })) };
    const answer = await this.#brain.call('catch_up', {
      hand, board, in_hand: s.folded.map((f) => !f), bets, stacks: [], pot: null, to_act: toAct,
    });
    return answer.hand;
  }

  async #ask() {
    const hand = await this.#rebuild(0);
    this.#say('Simulando…');
    const decision = await this.#brain.think(hand, { time: 2000, onUpdate: (r) => this.#sheet.show(r, { busy: true }) });
    const view = await this.#brain.view(hand);
    this.#save();
    Object.assign(this.#state, { hand, decision, bets: view.players.map((p) => p.bet), paidBefore: view.players.map((p) => p.paid - p.bet) });
    this.#sheet.show(decision);
    this.#draw();
    this.#say(`Farol: ${decision.label.toLowerCase()}. ¿Qué has hecho tú?`);
    this.#bar.ask(view, this.#setup.bb / 2).then((action) => this.#guard(() => this.#played(hand, action)));
    this.#bar.suggest(decision.action);
  }

  /** Ha cambiado la manera de jugar con el consejo ya dado: se vuelve a mirar la misma situación. */
  async #rethink() {
    const { hand } = this.#state;
    const decision = await this.#brain.think(hand, { time: 1000, onUpdate: (r) => this.#sheet.show(r, { busy: true }) });
    if (this.#state.hand !== hand || !this.#state.decision) return;
    this.#state.decision = decision;
    this.#sheet.show(decision);
    this.#say(`Farol: ${decision.label.toLowerCase()}. ¿Qué has hecho tú?`);
    this.#bar.suggest(decision.action);
  }

  async #played(hand, action) {
    const next = { ...hand, actions: [...hand.actions, action] };
    const view = await this.#brain.view(next);
    this.#save();
    Object.assign(this.#state, { hand: next, decision: null, acted: true, over: action === 'f' || view.over });
    if (view.street === ['preflop', 'flop', 'turn', 'river'][this.#state.street] && !view.over) this.#state.bets = view.players.map((p) => p.bet);
    else this.#state.bets[0] = action === 'f' ? this.#state.bets[0] : Math.max(...this.#state.bets);
    this.#state.folded[0] = action === 'f';
    this.#draw();
  }

  async #nextStreet() {
    const { street, board, hole } = this.#state;
    const count = BOARD[street + 1];
    const cards = await pickCards({ title: NEXT[street], count, current: board, taken: hole });
    if (!cards) return;
    const bets = this.#state.bets.map(() => 0);
    const hand = await this.#rebuild(null, cards, bets);
    const view = await this.#brain.view(hand);
    this.#save();
    Object.assign(this.#state, { hand, street: street + 1, board: cards, bets, before: view.pot, acted: false, over: view.over, paidBefore: view.players.map((p) => p.paid) });
    this.#draw();
  }

  /** Cierra la mano: si se dice quién ganó, se ajustan las fichas y Farol aprende de cada rival. */
  async #endHand(winners = null) {
    const s = this.#state;
    const played = s.hand.actions.length > 0;
    if (played && !winners) winners = await this.#askWinner();
    if (played) {
      let hand = s.hand;
      try {
        hand = await this.#rebuild(null);
      } catch {
        // Si lo último marcado no cuadra, se aprende de lo que ya se sabía.
      }
      const { profiles, styles } = await this.#brain.call('learn', { hand });
      profiles.forEach((profile, i) => { if (i) Object.assign(this.#person(i), { profile, label: styles[i] }); });
      const view = await this.#brain.view(hand);
      const paid = view.players.map((p) => p.paid);
      view.players.forEach((p, i) => { this.#person(i).stack = p.stack; });
      if (winners?.length) {
        const share = paid.reduce((a, b) => a + b, 0) / winners.length;
        for (const w of winners) this.#person(w).stack = Math.round((this.#person(w).stack + share) * 100) / 100;
      }
    }
    for (let i = 0; i < this.#setup.players; i++) if (!(this.#person(i).stack > 0)) this.#person(i).stack = this.#setup.stack;
    this.#setup.dealer = (this.#setup.dealer + 1) % this.#setup.players;
    store.set('consejero', this.#setup);
    await this.#newHand();
  }

  #askWinner() {
    return new Promise((done) => {
      let answer = [];
      const still = this.#state.folded.map((f, i) => [f, i]).filter(([f]) => !f).map(([, i]) => i);
      const dialog = openDialog('¿Quién se ha llevado el bote?', el('div', { class: 'formulario' },
        el('p', { class: 'comentario' }, 'Sirve para llevar la cuenta de las fichas de cada uno.'),
        el('div', { class: 'opciones-rapidas' }, still.map((i) => el('button', { type: 'button', class: 'secundario', onclick: () => { answer = [i]; dialog.close(); } }, i ? this.#person(i).name : 'Yo')),
          el('button', { type: 'button', class: 'secundario', onclick: () => dialog.close() }, 'No lo sé'))));
      dialog.addEventListener('close', () => done(answer));
    });
  }

  // --- Dibujo -----------------------------------------------------------------------------------

  #say(text, warn = false) {
    this.#ui.guide.textContent = text;
    this.#ui.guide.classList.toggle('aviso', warn);
  }

  #draw() {
    const s = this.#state;
    const { hand, bets, folded, hole, board, before } = s;
    const step = this.#step();
    this.#ui.main.hidden = !step;
    if (step) this.#ui.main.textContent = step.text;
    this.#ui.undo.disabled = !this.#undo.length;
    this.#ui.modes.hidden = Boolean(s.decision) || s.over;
    for (const b of this.#ui.modes.children) b.setAttribute('aria-pressed', String(b.dataset.modo === this.#mode));
    if (!s.decision) {
      this.#say(s.over ? 'Mano terminada.' : hole.length < 2 ? 'Toca los huecos de tus cartas para ponerlas.'
        : { fold: 'Toca a quien se haya retirado.', bet: 'Toca a quien haya apostado o subido.', data: 'Toca a un jugador para cambiar su nombre, sus fichas o quién reparte.' }[this.#mode]);
    }
    this.#table.render({
      turn: s.decision || (step?.text === '¿Qué hago?') ? 0 : null,
      pot: before + bets.reduce((a, b) => a + b, 0),
      board,
      seats: hand.players.map((p, i) => ({
        name: this.#person(i).name,
        stack: this.#left(i) - bets[i],
        bet: bets[i],
        folded: folded[i],
        dealer: i === hand.button,
        cards: i === 0 ? (hole.length ? hole : null) : null,
        made: i === 0 ? s.decision?.hand || STREETS[s.street] : '',
        note: folded[i] ? 'Se ha retirado' : '',
      })),
    });
  }

  #openSettings() {
    const s = this.#setup;
    const players = el('select', { id: 'consejero-jugadores' }, [2, 3, 4, 5, 6, 7, 8, 9].map((n) => el('option', { value: n, selected: n === s.players }, n)));
    const field = (id, value) => el('input', { type: 'text', inputmode: 'decimal', id, value: money(value) });
    const [sb, bb, stack] = [field('consejero-pequena', s.sb), field('consejero-grande', s.bb), field('consejero-fichas', s.stack)];
    const form = el('form', { class: 'formulario', method: 'dialog' },
      el('label', { for: 'consejero-jugadores' }, 'Jugadores con cartas', players),
      el('div', { class: 'dos' }, el('label', { for: 'consejero-pequena' }, 'Ciega pequeña', sb), el('label', { for: 'consejero-grande' }, 'Ciega grande', bb)),
      el('label', { for: 'consejero-fichas' }, 'Fichas de cada uno', stack),
      el('p', { class: 'comentario' }, 'Si alguien tiene una cantidad distinta, cámbiala después tocando a ese jugador en «Datos».'),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, 'Empezar mano nueva')));
    openDialog('Tu partida', form);
    form.addEventListener('submit', () => this.#guard(async () => {
      const chips = parseNumber(stack.value) || s.stack;
      Object.assign(s, { players: Number(players.value), sb: parseNumber(sb.value) ?? s.sb, bb: parseNumber(bb.value) || s.bb, stack: chips, dealer: s.dealer % Number(players.value) });
      if (s.sb > s.bb) s.sb = s.bb / 2;
      for (const p of s.people) if (p) p.stack = chips;
      store.set('consejero', s);
      await this.#newHand();
    }));
  }
}

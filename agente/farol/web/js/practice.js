// «Jugar»: tú contra la máquina, con el Farol jugando por ti cuando lo enciendes. Hay mesa libre,
// duelo contra Farol y torneo con ciegas que suben.

import { ActionBar } from './actions.js';
import { style, styleBar } from './style.js';
import { Analysis, judge } from './analysis.js';
import { Log } from './log.js';
import { $, el, money, openDialog, plural, randomSeed, signed, store, wait } from './util.js';

export const STYLES = {
  amigo: ['Normal', 'Juega como un amigo cualquiera'],
  pagador: ['Pagador', 'Lo paga casi todo'],
  roca: ['Roca', 'Solo entra con cartas buenas'],
  maniaco: ['Loco', 'Apuesta y farolea sin parar'],
  serio: ['Serio', 'Sabe jugar'],
  farol: ['Farol', 'El mismo agente que juega por ti'],
};
const CROWD = [['Ana', 'amigo'], ['Luis', 'pagador'], ['Marta', 'serio'], ['Paco', 'maniaco'], ['Nuria', 'roca'], ['Iker', 'amigo'], ['Lola', 'pagador'], ['Javi', 'serio']];
const PACE = { lento: 1500, normal: 800, rapido: 220, turbo: 0 };
const PACES = [['lento', 'Lento'], ['normal', 'Normal'], ['rapido', 'Rápido'], ['turbo', 'Turbo']];
const STREET = { preflop: 'Antes del flop', flop: 'Flop', turn: 'Turn', river: 'River' };
const DEFAULTS = { game: 'mesa', players: 6, stack: 100, sb: 1, bb: 2, entrants: 6, pace: 'normal', styles: CROWD.map((c) => c[1]), showStyles: true, always: false, comment: true };
const HISTORY_LIMIT = 3000;

/** Ciegas de los juegos con final, y con cuántas fichas se empieza. */
const LEVELS = [[10, 20], [15, 30], [25, 50], [50, 100], [75, 150], [100, 200], [150, 300], [200, 400], [300, 600], [500, 1000], [1000, 2000]];
const CHIPS = 1500;
export const GAMES = {
  mesa: { name: 'Mesa libre' },
  duelo: { name: 'Duelo', hands: 10, again: 'Otro duelo', won: 'Has ganado el duelo a Farol', lost: () => 'Farol te ha ganado el duelo' },
  torneo: { name: 'Torneo', hands: 8, again: 'Otro torneo', won: 'Has ganado el torneo', lost: (place, of) => `Quedas en el puesto ${place} de ${of}` },
};

export class Practice {
  #brain; #table; #ui; #bar; #log; #sheet;
  #settings; #results; #known;
  /** Partida en curso: jugadores sentados (el primero eres tú), botón, manos jugadas y cuántos empezaron. */
  #game = null;
  #farol = false;
  #run = 0;
  #active = false;
  #wake = [];
  #hand = null; #view = null; #notes = []; #shown = 0;
  /** Lo que piensa Farol de la situación actual: la promesa del resultado y si se está enseñando. */
  #study = { result: null, last: null, visible: false, stop: null };
  onResult = () => {};

  constructor(root, brain, table) {
    this.#brain = brain;
    this.#table = table;
    this.#ui = {
      root, games: $('.juegos', root), state: $('.estado', root), actions: $('.acciones', root), pilot: $('.al-mando', root), next: $('.siguiente', root),
      toggle: $('.interruptor input', root), ask: $('.consejo', root), thinking: $('.pensar', root), settings: $('.ajustes', root),
    };
    $('.mandos', root).append(styleBar());
    style.watch(() => this.#restyle());
    this.#bar = new ActionBar(this.#ui.actions);
    this.#sheet = new Analysis(this.#ui.thinking);
    this.#sheet.replace(...idle());
    this.#log = new Log($('.relato ol', root), $('.anuncio', root));
    this.#settings = { ...DEFAULTS, ...store.get('mesa.ajustes', {}) };
    this.#results = store.get('mesa.resultados', []);
    this.#known = store.get('mesa.rivales', {});
    this.#ui.toggle.addEventListener('change', () => this.setFarol(this.#ui.toggle.checked));
    this.#ui.ask.addEventListener('click', () => this.#showAdvice());
    this.#ui.next.addEventListener('click', () => this.#ring('next'));
    this.#ui.settings.addEventListener('click', () => this.#openSettings());
    this.#sit(store.get(`juego.${this.#kind}`, null));
    this.#drawGames();
  }

  get #kind() {
    return GAMES[this.#settings.game] ? this.#settings.game : 'mesa';
  }

  get results() {
    return this.#results;
  }

  /** Torneos y duelos terminados: `{ game, place, of, farol }`. */
  get finished() {
    return store.get('juegos.terminados', []);
  }

  get rivals() {
    return Object.entries(this.#known).map(([name, known]) => ({ name, ...known }));
  }

  /** La mesa se para mientras se mira otra sección. */
  setActive(active) {
    this.#active = active;
    if (active) this.#ring('active');
    else this.#stopStudy();
    if (active && !this.#run) this.#start();
  }

  setFarol(on) {
    this.#farol = on;
    this.#ui.toggle.checked = on;
    this.#ui.root.classList.toggle('encendido', on);
    this.#ui.ask.hidden = on;
    this.#drawPilot();
    if (on) {
      if (!this.#game.over) this.#ring('next');
      this.#ring('farol');
    } else if (!this.#settings.always) {
      this.#stopStudy();
    }
  }

  /** Con el Farol encendido, donde estaban los botones se ve cómo va y a qué ritmo juega. */
  #drawPilot() {
    this.#ui.pilot.hidden = !this.#farol;
    if (!this.#farol) return;
    const own = this.#results.filter((r) => r[1]).map((r) => r[0]);
    const total = own.reduce((a, b) => a + b, 0);
    this.#ui.pilot.replaceChildren(
      el('p', {}, el('b', {}, 'Farol juega por ti. '), this.#kind === 'mesa' && own.length ? `Lleva ${plural(own.length, 'mano', 'manos')} y ${signed(total)} ciegas.` : ''),
      el('div', { class: 'ritmo', role: 'group', 'aria-label': 'Ritmo' }, PACES.map(([key, name]) => el('button', {
        type: 'button', 'aria-pressed': String(key === this.#settings.pace),
        onclick: () => { this.#settings.pace = key; store.set('mesa.ajustes', this.#settings); this.#drawPilot(); },
      }, name))));
  }

  #drawGames() {
    this.#ui.games.replaceChildren(...Object.entries(GAMES).map(([key, { name }]) => el('button', {
      type: 'button', 'aria-pressed': String(key === this.#kind), onclick: () => key !== this.#kind && this.#change(key),
    }, name)));
  }

  /** Cambia de juego. El que se deja a medias se queda guardado y sigue donde estaba al volver. */
  #change(game) {
    this.#settings.game = game;
    store.set('mesa.ajustes', this.#settings);
    this.#sit(store.get(`juego.${game}`, null));
    this.#drawGames();
    this.#start();
  }

  snapshot() {
    return { farol: this.#farol };
  }

  forgetRivals() {
    this.#known = {};
    store.set('mesa.rivales', {});
  }

  resetResults() {
    this.#results = [];
    store.set('mesa.resultados', []);
    store.set('juegos.terminados', []);
  }

  // --- Mesa y jugadores -------------------------------------------------------------------------

  #sit(saved) {
    const { players, stack, bb, styles, entrants } = this.#settings;
    const game = this.#kind;
    const crowd = game === 'duelo' ? [['Farol', 'farol']] : CROWD.slice(0, (game === 'torneo' ? entrants : players) - 1).map(([name], i) => [name, styles[i]]);
    if (saved?.players?.length > 1 && !saved.over && (game !== 'mesa' || saved.players.length === crowd.length + 1)) {
      this.#game = saved;
      // El estilo de cada uno manda el que haya ahora en los ajustes.
      if (game !== 'duelo') for (const p of saved.players.slice(1)) p.style = styles[CROWD.findIndex(([name]) => name === p.name)] ?? p.style;
      return;
    }
    const chips = game === 'mesa' ? stack * bb : CHIPS;
    const seats = [['Tú', null], ...crowd].map(([name, style]) => ({ name, style, stack: chips }));
    this.#game = { players: seats, of: seats.length, button: Math.floor(Math.random() * seats.length), hands: 0, over: false };
  }

  #start() {
    const run = ++this.#run;
    this.#bar.clear();
    this.#stopStudy();
    this.#ui.next.hidden = true;
    if (!this.#farol) this.#sheet.replace(...idle());
    this.#loop(run).catch((error) => {
      if (run !== this.#run) return;
      this.#sheet.replace(el('h2', {}, 'La mesa se ha parado'), el('p', {}, `${error.message}. Pulsa «Siguiente mano» para repartir otra vez.`));
      this.#ui.next.hidden = false;
      this.#until('next').then(() => run === this.#run && this.#start());
    });
  }

  async #loop(run) {
    while (run === this.#run) {
      await this.#playHand(run);
      if (run !== this.#run) return;
      const { over } = this.#game;
      this.#ui.next.textContent = over ? GAMES[this.#kind].again : 'Siguiente mano';
      this.#ui.next.hidden = this.#farol && !over;
      const auto = this.#farol && !over ? wait(400 + 2 * PACE[this.#settings.pace]) : new Promise(() => {});
      await Promise.race([auto, this.#until('next')]);
      if (run !== this.#run) return;
      this.#ui.next.hidden = true;
      if (over) this.#sit(null);
    }
  }

  /** Espera a que suene un aviso: `next`, `farol` o `active`. */
  #until(name) {
    return new Promise((done) => this.#wake.push([name, done]));
  }

  #ring(name) {
    const mine = this.#wake.filter(([n]) => n === name);
    this.#wake = this.#wake.filter(([n]) => n !== name);
    for (const [, done] of mine) done();
  }

  async #pause(ms, run) {
    if (ms > 0) await wait(ms);
    while (!this.#active && run === this.#run) await this.#until('active');
  }

  // --- Una mano ---------------------------------------------------------------------------------

  /** Ciegas de la próxima mano y cuántas faltan para que suban. */
  #blinds() {
    const { sb, bb } = this.#settings;
    if (this.#kind === 'mesa') return { sb, bb };
    const every = GAMES[this.#kind].hands;
    const level = Math.min(LEVELS.length - 1, Math.floor(this.#game.hands / every));
    return { sb: LEVELS[level][0], bb: LEVELS[level][1], left: every - (this.#game.hands % every), last: level === LEVELS.length - 1 };
  }

  async #playHand(run) {
    const game = this.#game;
    const { sb, bb, left, last } = this.#blinds();
    if (this.#kind === 'mesa') for (const p of game.players) if (p.stack < bb) p.stack = this.#settings.stack * bb;
    const n = game.players.length;
    game.button = (game.button + 1) % n;
    game.hands++;
    this.#ui.state.hidden = this.#kind === 'mesa';
    this.#ui.state.textContent = `${n === 2 ? 'Mano a mano' : `Quedan ${n} de ${game.of}`}. Ciegas ${sb}/${bb}${last ? '' : left === 1 ? ', suben en la próxima mano' : `, suben en ${left} manos`}.`;
    const { board, holes } = await this.#brain.deal(n);
    if (run !== this.#run) return;
    this.#hand = {
      players: game.players.map((p, i) => ({ name: p.name, stack: p.stack, cards: holes[i] })),
      button: game.button, sb, bb, hero: 0, board, actions: [],
    };
    this.#notes = Array(n).fill('');
    this.#shown = 0;
    this.#log.clear();
    this.#log.heading(STREET.preflop);
    this.#view = await this.#brain.view(this.#hand);
    let street = 'preflop';
    let quick = false;

    while (run === this.#run && !this.#view.over) {
      if (this.#view.street !== street) {
        street = this.#view.street;
        this.#notes = this.#notes.map((note, i) => (this.#view.players[i].folded ? note : ''));
        this.#log.heading(`${STREET[street]}: ${this.#boardText(this.#view.board_cards)}`);
        this.#draw(null);
        await this.#pause(quick ? 120 : PACE[this.#settings.pace] * 0.8, run);
      }
      const p = this.#view.to_act;
      this.#draw(p);
      const action = p === 0 ? await this.#myTurn(run) : await this.#botTurn(p, quick ? 60 : PACE[this.#settings.pace], run);
      if (run !== this.#run) return;
      this.#record(p, action);
      if (p === 0 && action === 'f' && !this.#farol) quick = true;
      this.#hand.actions.push(action);
      this.#view = await this.#brain.view(this.#hand);
    }
    if (run === this.#run) await this.#finish(run, quick);
  }

  #boardText(count) {
    return this.#hand.board.slice(0, count).map((c) => c.replace('T', '10').replace('s', '♠').replace('h', '♥').replace('d', '♦').replace('c', '♣')).join(' ');
  }

  #record(p, action) {
    const { players, legal, street } = this.#view;
    const amount = Number(action.slice(1));
    const allIn = action.startsWith('r') ? amount >= legal.max_raise : action === 'c' && legal.to_call >= players[p].stack;
    const raising = Math.max(...players.map((x) => x.bet)) > 0;
    const me = p === 0;
    const verb = {
      f: ['Se retira', 'Te retiras'], x: ['Pasa', 'Pasas'],
      c: [`Paga ${money(legal.to_call)}`, `Pagas ${money(legal.to_call)}`],
      r: raising || street === 'preflop' ? [`Sube a ${money(amount)}`, `Subes a ${money(amount)}`] : [`Apuesta ${money(amount)}`, `Apuestas ${money(amount)}`],
    }[action[0]];
    this.#notes[p] = verb[0] + (allIn ? ', all-in' : '');
    this.#log.add((me ? verb[1] : `${players[p].name} ${verb[0].toLowerCase()}`) + (allIn ? ', all-in' : ''));
  }

  async #botTurn(p, delay, run) {
    const { style } = this.#game.players[p];
    const pause = this.#pause(delay * (0.6 + 0.8 * Math.random()), run);
    // Mientras juegan los demás, el análisis sigue: cómo va la mano y qué pueden llevar.
    if ((this.#farol || this.#settings.always) && delay > 100 && !this.#view.players[0].folded) this.#think(delay, { title: 'Esperando tu turno' });
    const { action } = await this.#brain.call('bot', { hand: this.#seenBy(p), style, seed: randomSeed(), samples: 4000 });
    await pause;
    return action;
  }

  async #myTurn(run) {
    if (this.#farol) return this.#farolTurn(run);
    const { always, comment, pace } = this.#settings;
    const chosen = this.#bar.ask(this.#view, this.#hand.bb / 2);
    this.#stopStudy();
    if (always || comment) {
      const study = this.#think(Math.max(1200, PACE[pace]), {}, always);
      if (always) study.result.then((r) => this.#study === study && !study.stop.signal.aborted && this.#bar.suggest(r.action));
    }
    const action = await Promise.race([chosen, this.#until('farol').then(() => null)]);
    if (run !== this.#run) return 'f';
    if (action === null) {
      this.#bar.clear();
      return this.#farolTurn(run);
    }
    if (comment && this.#study.result) this.#comment(this.#study.result, action);
    return action;
  }

  async #farolTurn(run) {
    const started = performance.now();
    const pace = PACE[this.#settings.pace];
    const decision = await this.#think(pace * 1.2).result;
    if (run !== this.#run) return 'f';
    this.#notes[0] = decision.label;
    this.#draw(0);
    await this.#pause(pace * 1.6 - (performance.now() - started), run);
    return decision.action;
  }

  // --- Lo que piensa Farol ----------------------------------------------------------------------

  /** Analiza la situación en directo durante `time` ms, o hasta que cambie. */
  #think(time, extra = {}, visible = true) {
    this.#stopStudy();
    const stop = new AbortController();
    const study = this.#study = { last: null, visible, extra, stop, result: null };
    const draw = (result, busy) => {
      study.last = result;
      if (study.visible && !stop.signal.aborted) this.#sheet.show(result, { ...extra, busy });
    };
    study.result = this.#brain.think(this.#seenBy(0, true), { time, signal: stop.signal, onUpdate: (r) => draw(r, true) })
      .then((r) => { draw(r, false); return r; });
    // Si nadie espera el resultado, un fallo no debe quedar suelto: quien juega lo vuelve a pedir.
    study.result.catch(() => {});
    return study;
  }

  /** Ha cambiado la manera de jugar: si se estaba enseñando un consejo, se vuelve a pensar. */
  #restyle() {
    if (this.#farol || !this.#study.visible || !this.#study.result || this.#view?.over || this.#view?.to_act !== 0) return;
    const study = this.#think(1200);
    study.result.then((r) => { if (this.#study === study && !study.stop.signal.aborted) this.#bar.suggest(r.action); }, () => {});
  }

  #stopStudy() {
    this.#study.stop?.abort();
    this.#study = { result: null, last: null, visible: false, stop: null };
  }

  /** El usuario pide consejo: se enseña lo que ya se estuviera pensando, o se empieza a pensar. */
  #showAdvice() {
    if (!this.#view || this.#view.over || this.#view.to_act !== 0) return;
    if (this.#study.result) {
      this.#study.visible = true;
      if (this.#study.last) this.#sheet.show(this.#study.last, this.#study.extra);
    } else {
      this.#think(1800);
    }
    this.#study.result.then((r) => { if (this.#view.to_act === 0) this.#bar.suggest(r.action); });
    this.#ui.thinking.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  async #comment(advice, action) {
    const decision = await advice;
    const verdict = judge(decision, action);
    if (verdict && !this.#farol) this.#sheet.show(decision, { chosen: verdict.choice, comment: verdict.text, title: `Farol: ${decision.label.toLowerCase()}` });
  }

  /** La mano tal como la ve un jugador: sus cartas y las que ya están en la mesa, nada más. */
  #seenBy(p, withProfiles = false) {
    const { players, board, ...rest } = this.#hand;
    return {
      ...rest,
      hero: p,
      board: board.slice(0, this.#view.board_cards),
      players: players.map((x, i) => ({ name: x.name, stack: x.stack, cards: i === p ? x.cards : undefined, profile: withProfiles && i ? this.#known[x.name]?.profile : undefined })),
    };
  }

  // --- Final de la mano y del juego -------------------------------------------------------------

  async #finish(run, quick) {
    const v = this.#view;
    const { bb } = this.#hand;
    const reveal = v.showdown;
    this.#notes = this.#notes.map((note, i) => (v.players[i].folded ? note : ''));
    // Con todos all-in, las cartas que faltan salen una ronda tras otra.
    for (const count of [3, 4, 5]) {
      if (reveal && count > this.#shown) {
        this.#draw(null, { reveal, count, live: true });
        await this.#pause(quick ? 200 : Math.max(PACE[this.#settings.pace], 60), run);
      }
    }
    if (run !== this.#run) return;
    const winners = v.players.map((p, i) => ({ ...p, i })).filter((p) => p.won > 0 && (p.won > p.paid || !v.players.some((q) => q.won > q.paid)));
    const text = winners.map((w) => `${w.i ? `${w.name} gana` : 'Ganas'} ${money(w.won)}${w.made ? ` con ${w.made}` : ''}`).join('. ');
    this.#log.add(text);

    const game = this.#game;
    game.players.forEach((p, i) => { p.stack = Math.round((v.players[i].stack + v.players[i].won) * 100) / 100; });
    const end = this.#kind === 'mesa' ? '' : this.#eliminate(v);
    this.#draw(null, { reveal, count: this.#shown, message: end || text });
    if (end) this.#log.add(end);
    if (this.#kind === 'mesa') {
      const net = v.players[0].won - v.players[0].paid;
      this.#results.push([Math.round((net / bb) * 100) / 100, this.#farol ? 1 : 0]);
      if (this.#results.length > HISTORY_LIMIT) this.#results.splice(0, this.#results.length - HISTORY_LIMIT);
      store.set('mesa.resultados', this.#results);
    }
    await this.#learn(reveal);
    store.set(`juego.${this.#kind}`, game);
    this.#drawPilot();
    this.onResult();
    if (!this.#settings.comment && !this.#farol && !this.#settings.always) this.#sheet.replace(...idle());
  }

  /** Quita de la mesa a quien se ha quedado sin fichas. Devuelve el desenlace si el juego ha terminado. */
  #eliminate(v) {
    const game = this.#game;
    const { won, lost } = GAMES[this.#kind];
    // Si caen varios a la vez, queda por delante quien tenía más fichas.
    const alive = game.players.filter((p) => p.stack > 0).length;
    const start = (i) => v.players[i].stack + v.players[i].paid;
    const place = game.players[0].stack > 0 ? 1 : alive + 1 + game.players.filter((p, i) => p.stack <= 0 && start(i) > start(0)).length;
    game.over = game.players[0].stack <= 0 || alive === 1;
    if (game.over) {
      store.set('juegos.terminados', [...this.finished, { game: this.#kind, place, of: game.of, farol: this.#farol ? 1 : 0 }].slice(-HISTORY_LIMIT));
      return place === 1 ? won : lost(place, game.of);
    }
    // El botón se queda en el último jugador que sigue sentado antes de donde estaba.
    const before = game.players.slice(0, game.button + 1).filter((p) => p.stack > 0).length;
    game.players = game.players.filter((p) => p.stack > 0);
    game.button = (before - 1 + game.players.length) % game.players.length;
    return '';
  }

  /** Farol ajusta su idea de cada rival con lo que se ha visto: las acciones y las cartas enseñadas. */
  async #learn(reveal) {
    const hand = this.#seenBy(0, true);
    hand.players.forEach((p, i) => { if (reveal && !this.#view.players[i].folded) p.cards = this.#hand.players[i].cards; });
    const { profiles, styles } = await this.#brain.call('learn', { hand });
    hand.players.forEach((p, i) => { if (i) this.#known[p.name] = { profile: profiles[i], label: styles[i] }; });
    store.set('mesa.rivales', this.#known);
  }

  // --- Dibujo -----------------------------------------------------------------------------------

  #draw(turn, { reveal = false, count = this.#view.board_cards, message = '', live = false } = {}) {
    const settled = Boolean(message);
    const v = this.#view;
    if (!live) count = Math.max(count, this.#shown);
    this.#shown = count;
    this.#table.render({
      turn,
      pot: settled ? 0 : v.pot,
      message,
      board: this.#hand.board.slice(0, count),
      seats: v.players.map((p, i) => ({
        name: p.name,
        stack: settled ? p.stack + p.won : p.stack,
        bet: v.over ? 0 : p.bet,
        folded: p.folded,
        allIn: p.all_in && !settled,
        dealer: i === this.#hand.button,
        cards: i === 0 ? this.#hand.players[0].cards : reveal && !p.folded ? this.#hand.players[i].cards : null,
        won: settled ? p.won : 0,
        made: i === 0 ? (settled && p.made) || v.hand : settled ? p.made : '',
        note: settled && p.made ? p.made : this.#notes[i] || this.#styleOf(i),
      })),
    });
  }

  /** Antes del flop, mientras alguien no hace nada, se puede enseñar cómo juega. */
  #styleOf(i) {
    const p = this.#game.players.find((x) => x.name === this.#hand.players[i].name);
    return this.#settings.showStyles && i && p && this.#kind !== 'duelo' && this.#view.street === 'preflop' ? STYLES[p.style][0] : '';
  }

  // --- Ajustes ----------------------------------------------------------------------------------

  #openSettings() {
    const s = { ...this.#settings, styles: [...this.#settings.styles] };
    const game = this.#kind;
    const select = (id, label, value, choices, onchange) => el('label', { for: id }, el('span', {}, label),
      el('select', { id, onchange: (e) => onchange(e.target.value) }, choices.map(([v, t]) => el('option', { value: v, selected: String(v) === String(value) }, t))));
    const seats = game === 'torneo' ? 'entrants' : 'players';
    const rivals = el('div', { class: 'rivales-ajuste' });
    const drawRivals = () => rivals.replaceChildren(...CROWD.slice(0, s[seats] - 1).map(([name], i) =>
      select(`estilo-${i}`, name, s.styles[i], Object.entries(STYLES).map(([k, [t, d]]) => [k, `${t}: ${d.toLowerCase()}`]), (v) => { s.styles[i] = v; })));
    drawRivals();
    const check = (id, label, key) => el('label', { class: 'casilla', for: id }, el('input', { type: 'checkbox', id, checked: s[key], onchange: (e) => { s[key] = e.target.checked; } }), el('span', {}, label));
    const again = { mesa: 'Empezar mesa nueva', duelo: 'Empezar otro duelo', torneo: 'Empezar otro torneo' }[game];
    const form = el('form', { class: 'formulario', method: 'dialog' },
      game !== 'duelo' && select('ajuste-jugadores', 'Jugadores', s[seats], [2, 3, 4, 5, 6, 7, 8, 9].slice(game === 'torneo' ? 1 : 0).map((n) => [n, n]), (v) => { s[seats] = Number(v); drawRivals(); }),
      game === 'mesa' && select('ajuste-fichas', 'Fichas al empezar', s.stack, [20, 50, 100, 200].map((n) => [n, `${n * s.bb} (${n} ciegas)`]), (v) => { s.stack = Number(v); }),
      select('ajuste-ritmo', 'Ritmo', s.pace, PACES, (v) => { s.pace = v; }),
      game !== 'duelo' && el('fieldset', {}, el('legend', {}, 'Rivales'), rivals),
      game !== 'duelo' && check('ajuste-estilos', 'Enseñar cómo juega cada rival', 'showStyles'),
      check('ajuste-siempre', 'Enseñarme siempre lo que haría Farol', 'always'),
      check('ajuste-comentar', 'Comentar mis jugadas', 'comment'),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, again),
        el('button', { type: 'button', class: 'secundario', onclick: () => { this.#apply(s, false); dialog.close(); } }, 'Guardar y seguir')));
    const dialog = openDialog(`Ajustes: ${GAMES[game].name.toLowerCase()}`, form);
    form.addEventListener('submit', () => this.#apply(s, true));
  }

  #apply(settings, restart) {
    const other = this.#kind === 'mesa' && settings.players !== this.#settings.players;
    this.#settings = settings;
    store.set('mesa.ajustes', settings);
    if (restart || other) {
      this.#sit(null);
      this.#start();
      return;
    }
    if (this.#kind !== 'duelo') for (const p of this.#game.players.slice(1)) p.style = settings.styles[CROWD.findIndex(([name]) => name === p.name)];
    if (this.#view) this.#draw(this.#view.over ? null : this.#view.to_act);
  }
}

/** Lo que se ve en el cuaderno antes de que Farol haya dicho nada. */
const idle = () => [el('header', {}, el('h2', {}, 'Lo que piensa Farol')),
  el('p', {}, 'Cuando te toque, pulsa «¿Qué haría?» y verás en directo qué jugada le gana más, tus opciones y qué pueden llevar los demás.')];

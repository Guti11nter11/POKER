// Mesa de práctica: tú contra bots, con el Farol jugando por ti cuando lo enciendes.

import { ActionBar } from './actions.js';
import { Log } from './log.js';
import { judge, renderDecision } from './thinking.js';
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
const DEFAULTS = { players: 6, stack: 100, sb: 1, bb: 2, pace: 'normal', styles: CROWD.map((c) => c[1]), showStyles: true, comment: true };
const HISTORY_LIMIT = 3000;

export class Practice {
  #brain; #table; #ui; #bar; #log;
  #settings; #players = []; #button = 0; #results;
  #farol = false;
  #run = 0;
  #active = false;
  #wake = [];
  #hand = null; #view = null; #notes = []; #advice = null; #shown = 0;
  onResult = () => {};

  constructor(root, brain, table) {
    this.#brain = brain;
    this.#table = table;
    this.#ui = {
      root, actions: $('.acciones', root), pilot: $('.al-mando', root), next: $('.siguiente', root), toggle: $('.interruptor input', root),
      ask: $('.consejo', root), thinking: $('.pensar', root), settings: $('.ajustes', root),
    };
    this.#bar = new ActionBar(this.#ui.actions);
    this.#log = new Log($('.relato ol', root), $('.anuncio', root));
    this.#settings = { ...DEFAULTS, ...store.get('mesa.ajustes', {}) };
    this.#results = store.get('mesa.resultados', []);
    this.#ui.toggle.addEventListener('change', () => this.setFarol(this.#ui.toggle.checked));
    this.#ui.ask.addEventListener('click', () => this.#showAdvice());
    this.#ui.next.addEventListener('click', () => this.#ring('next'));
    this.#ui.settings.addEventListener('click', () => this.#openSettings());
    this.#sit(store.get('mesa.jugadores', null));
  }

  get results() {
    return this.#results;
  }

  get rivals() {
    return this.#players.slice(1);
  }

  /** La mesa se para mientras se mira otra pestaña. */
  setActive(active) {
    this.#active = active;
    if (active) this.#ring('active');
    if (active && !this.#run) this.#start();
  }

  setFarol(on) {
    this.#farol = on;
    this.#ui.toggle.checked = on;
    this.#ui.root.classList.toggle('encendido', on);
    this.#ui.ask.hidden = on;
    this.#drawPilot();
    if (on) {
      this.#ring('next');
      this.#ring('farol');
    }
  }

  /** Con el Farol encendido, donde estaban los botones se ve cómo va y a qué ritmo juega. */
  #drawPilot() {
    this.#ui.pilot.hidden = !this.#farol;
    if (!this.#farol) return;
    const own = this.#results.filter((r) => r[1]).map((r) => r[0]);
    const total = own.reduce((a, b) => a + b, 0);
    this.#ui.pilot.replaceChildren(
      el('p', {}, el('b', {}, 'Farol juega por ti. '), own.length ? `Lleva ${plural(own.length, 'mano', 'manos')} y ${signed(total)} ciegas.` : ''),
      el('div', { class: 'ritmo', role: 'group', 'aria-label': 'Ritmo' }, PACES.map(([key, name]) => el('button', {
        type: 'button', 'aria-pressed': String(key === this.#settings.pace),
        onclick: () => { this.#settings.pace = key; store.set('mesa.ajustes', this.#settings); this.#drawPilot(); },
      }, name))));
  }

  snapshot() {
    return { farol: this.#farol };
  }

  forgetRivals() {
    for (const p of this.#players) { delete p.profile; delete p.label; }
    store.set('mesa.jugadores', this.#players);
  }

  resetResults() {
    this.#results = [];
    store.set('mesa.resultados', []);
  }

  // --- Mesa y jugadores -------------------------------------------------------------------------

  #sit(saved) {
    const { players, stack, bb, styles } = this.#settings;
    const chips = stack * bb;
    this.#players = Array.from({ length: players }, (_, i) => {
      const [name] = CROWD[i - 1] || ['Tú'];
      const old = saved?.find((p) => p.name === name);
      return { name, style: i ? styles[i - 1] : null, stack: old?.stack > 0 ? old.stack : chips, profile: old?.profile };
    });
    this.#button = Math.floor(Math.random() * players);
  }

  #start() {
    const run = ++this.#run;
    this.#bar.clear();
    this.#loop(run).catch((error) => {
      if (run !== this.#run) return;
      this.#ui.thinking.replaceChildren(el('h2', {}, 'La mesa se ha parado'), el('p', {}, `${error.message}. Pulsa «Siguiente mano» para repartir otra vez.`));
      this.#ui.next.hidden = false;
      this.#until('next').then(() => run === this.#run && this.#start());
    });
  }

  async #loop(run) {
    while (run === this.#run) {
      await this.#playHand(run);
      if (run !== this.#run) return;
      this.#ui.next.hidden = this.#farol;
      const auto = this.#farol ? wait(400 + 2 * PACE[this.#settings.pace]) : new Promise(() => {});
      await Promise.race([auto, this.#until('next')]);
      this.#ui.next.hidden = true;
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

  async #playHand(run) {
    const { sb, bb, stack } = this.#settings;
    for (const p of this.#players) if (p.stack < bb) p.stack = stack * bb;
    const n = this.#players.length;
    this.#button = (this.#button + 1) % n;
    const { board, holes } = await this.#brain.deal(n);
    this.#hand = {
      players: this.#players.map((p, i) => ({ name: p.name, stack: p.stack, cards: holes[i] })),
      button: this.#button, sb, bb, hero: 0, board, actions: [],
    };
    this.#notes = Array(n).fill('');
    this.#advice = null;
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
    const { style } = this.#players[p];
    const thinking = this.#brain.call('bot', { hand: this.#seenBy(p), style, seed: randomSeed(), samples: 4000 });
    const [{ action }] = await Promise.all([thinking, this.#pause(delay * (0.6 + 0.8 * Math.random()), run)]);
    return action;
  }

  async #myTurn(run) {
    this.#advice = null;
    if (this.#farol) return this.#farolTurn(run);
    const chosen = this.#bar.ask(this.#view, this.#settings.bb / 2);
    if (this.#settings.comment) this.#advise();
    const action = await Promise.race([chosen, this.#until('farol').then(() => null)]);
    if (run !== this.#run) return 'f';
    if (action === null) {
      this.#bar.clear();
      return this.#farolTurn(run);
    }
    if (this.#settings.comment) this.#comment(action);
    return action;
  }

  async #farolTurn(run) {
    const started = performance.now();
    const decision = await this.#advise();
    if (run !== this.#run) return 'f';
    renderDecision(this.#ui.thinking, decision);
    this.#notes[0] = decision.label;
    this.#draw(0);
    await this.#pause(PACE[this.#settings.pace] * 1.2 - (performance.now() - started), run);
    return decision.action;
  }

  #advise() {
    this.#advice ||= this.#brain.decide(this.#seenBy(0, true));
    return this.#advice;
  }

  async #showAdvice() {
    if (!this.#view || this.#view.over || this.#view.to_act !== 0) return;
    const decision = await this.#advise();
    renderDecision(this.#ui.thinking, decision, { title: `Farol: ${decision.label.toLowerCase()}` });
    this.#ui.thinking.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  async #comment(action) {
    const decision = await this.#advice;
    const verdict = judge(decision, action);
    if (verdict) renderDecision(this.#ui.thinking, decision, { chosen: verdict.choice, comment: verdict.text, title: `Farol: ${decision.label.toLowerCase()}` });
  }

  /** La mano tal como la ve un jugador: sus cartas y las que ya están en la mesa, nada más. */
  #seenBy(p, withProfiles = false) {
    const { players, board, ...rest } = this.#hand;
    return {
      ...rest,
      hero: p,
      board: board.slice(0, this.#view.board_cards),
      players: players.map((x, i) => ({ name: x.name, stack: x.stack, cards: i === p ? x.cards : undefined, profile: withProfiles && i ? this.#players[i].profile : undefined })),
    };
  }

  async #finish(run, quick) {
    const v = this.#view;
    const { bb, comment } = this.#settings;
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
    this.#draw(null, { reveal, count: this.#shown, message: text });

    const net = v.players[0].won - v.players[0].paid;
    this.#results.push([Math.round((net / bb) * 100) / 100, this.#farol ? 1 : 0]);
    if (this.#results.length > HISTORY_LIMIT) this.#results.splice(0, this.#results.length - HISTORY_LIMIT);
    this.#players.forEach((p, i) => { p.stack = Math.round((v.players[i].stack + v.players[i].won) * 100) / 100; });
    await this.#learn(reveal);
    store.set('mesa.resultados', this.#results);
    store.set('mesa.jugadores', this.#players);
    this.#drawPilot();
    this.onResult();
    if (!comment && !this.#farol) this.#ui.thinking.replaceChildren(...idle());
  }

  /** Farol ajusta su idea de cada rival con lo que se ha visto: las acciones y las cartas enseñadas. */
  async #learn(reveal) {
    const hand = this.#seenBy(0, true);
    hand.players.forEach((p, i) => { if (reveal && !this.#view.players[i].folded) p.cards = this.#hand.players[i].cards; });
    const { profiles, styles } = await this.#brain.call('learn', { hand });
    this.#players.forEach((p, i) => { if (i) Object.assign(p, { profile: profiles[i], label: styles[i] }); });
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
        note: settled && p.made ? p.made : this.#notes[i] || (this.#settings.showStyles && i && !v.players[i].folded && v.street === 'preflop' ? STYLES[this.#players[i].style][0] : ''),
      })),
    });
  }

  #openSettings() {
    const s = { ...this.#settings, styles: [...this.#settings.styles] };
    const select = (id, label, value, choices, onchange) => el('label', { for: id }, el('span', {}, label),
      el('select', { id, onchange: (e) => onchange(e.target.value) }, choices.map(([v, t]) => el('option', { value: v, selected: String(v) === String(value) }, t))));
    const rivals = el('div', { class: 'rivales-ajuste' });
    const drawRivals = () => rivals.replaceChildren(...CROWD.slice(0, s.players - 1).map(([name], i) =>
      select(`estilo-${i}`, name, s.styles[i], Object.entries(STYLES).map(([k, [t, d]]) => [k, `${t}: ${d.toLowerCase()}`]), (v) => { s.styles[i] = v; })));
    drawRivals();
    const check = (id, label, key) => el('label', { class: 'casilla', for: id }, el('input', { type: 'checkbox', id, checked: s[key], onchange: (e) => { s[key] = e.target.checked; } }), el('span', {}, label));
    const form = el('form', { class: 'formulario', method: 'dialog' },
      select('ajuste-jugadores', 'Jugadores', s.players, [2, 3, 4, 5, 6, 7, 8, 9].map((n) => [n, n]), (v) => { s.players = Number(v); drawRivals(); }),
      select('ajuste-fichas', 'Fichas al empezar', s.stack, [20, 50, 100, 200].map((n) => [n, `${n * s.bb} (${n} ciegas)`]), (v) => { s.stack = Number(v); }),
      select('ajuste-ritmo', 'Ritmo', s.pace, PACES, (v) => { s.pace = v; }),
      el('fieldset', {}, el('legend', {}, 'Rivales'), rivals),
      check('ajuste-estilos', 'Enseñar cómo juega cada rival', 'showStyles'),
      check('ajuste-comentar', 'Comentar mis jugadas', 'comment'),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, 'Empezar mesa nueva'),
        el('button', { type: 'button', class: 'secundario', onclick: () => { this.#apply(s, false); dialog.close(); } }, 'Guardar y seguir')));
    const dialog = openDialog('Ajustes de la mesa', form);
    form.addEventListener('submit', () => this.#apply(s, true));
  }

  #apply(settings, restart) {
    const crowdChanged = settings.players !== this.#settings.players;
    this.#settings = settings;
    store.set('mesa.ajustes', settings);
    if (restart || crowdChanged) {
      this.#sit(null);
      this.#ui.next.hidden = true;
      this.#start();
    } else {
      this.#players.forEach((p, i) => { if (i) p.style = settings.styles[i - 1]; });
      if (this.#view) this.#draw(this.#view.over ? null : this.#view.to_act);
    }
  }
}

/** Lo que se ve en el cuaderno antes de que Farol haya dicho nada. */
export const idle = () => [el('header', {}, el('h2', {}, 'Lo que piensa Farol')),
  el('p', {}, 'Cuando te toque, aquí verás qué haría Farol y por qué: tus opciones de ganar, lo que rinde cada jugada y qué pueden llevar los demás.')];

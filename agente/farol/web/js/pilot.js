// Piloto: Farol juega en tu app. Mirar la pantalla y pulsar es cosa del programa instalado en el
// ordenador; esta página solo le da órdenes y enseña lo que ve y lo que piensa.

import { idle } from './practice.js';
import { renderDecision } from './thinking.js';
import { $, el, icon, openDialog, parseNumber, store, svg } from './util.js';

const LOCAL = ['127.0.0.1', 'localhost'].includes(location.hostname);
/** Momentos en los que hace falta que la persona mire. */
const ALARM = ['duda', 'atascado', 'ciego'];

const plainScene = { turn: null, pot: 0, message: '', board: [], seats: [{ name: 'Tú', stack: 0, bet: 0, cards: [null, null] }] };

export class Pilot {
  #root; #makeTable; #ui = {}; #table = null;
  #socket = null; #retry = 0;
  #status = null; #sources = null; #pilot = null;
  #frame = { shown: -1, loading: false };
  #alarmed = false; #decision = null;
  onHistory = () => {};

  constructor(root, makeTable) {
    this.#root = root;
    this.#makeTable = makeTable;
    if (LOCAL) this.#connect();
    else root.replaceChildren(remote());
  }

  static get local() {
    return LOCAL;
  }

  get history() {
    return this.#status?.history || [];
  }

  get rivals() {
    return this.#status?.rivals || [];
  }

  forget(what) {
    this.#send({ do: 'olvidar', what });
  }

  // --- Conexión con el programa ------------------------------------------------------------------

  #connect() {
    const socket = new WebSocket(`ws://${location.host}/api/ws`);
    this.#socket = socket;
    socket.addEventListener('open', () => { this.#retry = 0; this.#send({ do: 'fuentes' }); });
    socket.addEventListener('message', (e) => this.#receive(JSON.parse(e.data)));
    socket.addEventListener('close', () => {
      this.#status = null;
      this.#root.replaceChildren(sheet('He perdido el contacto con el programa',
        el('p', {}, 'Si has cerrado la ventana de Farol en el ordenador, vuelve a abrirla. Esta página se conecta sola.')));
      this.#table = null;
      this.#root.classList.remove('encendido');
      setTimeout(() => this.#connect(), Math.min(8000, 800 * 2 ** this.#retry++));
    });
  }

  #send(order) {
    if (this.#socket?.readyState === WebSocket.OPEN) this.#socket.send(JSON.stringify(order));
  }

  #receive(message) {
    if (message.type === 'estado') {
      this.#status = message;
      this.#pilot = message.pilot;
      this.#draw();
      this.onHistory();
    } else if (message.type === 'fuentes') {
      this.#sources = message;
      if (!this.#status?.running) this.#draw();
    } else if (message.type === 'piloto') {
      this.#pilot = message.pilot;
      this.#drawLive();
    } else if (message.type === 'mano') {
      Object.assign(this.#status, { history: message.history, rivals: message.rivals });
      this.onHistory();
    } else if (message.type === 'guardada') {
      this.#say(message.path ? `Captura guardada en ${message.path}` : 'Todavía no hay nada que guardar.');
    } else if (message.type === 'error') {
      this.#draw();
      this.#say(message.message, true);
    }
  }

  #say(text, bad = false) {
    const place = $('.parte', this.#root);
    if (!place) return;
    place.textContent = text;
    place.classList.toggle('malo', bad);
  }

  #draw() {
    if (!this.#status) return;
    if (this.#status.running) {
      if (!this.#table) this.#buildLive();
      this.#drawLive();
    } else {
      this.#table = null;
      this.#root.classList.remove('encendido');
      this.#root.replaceChildren(this.#setup());
    }
  }

  // --- Preparación -------------------------------------------------------------------------------

  #setup() {
    const { source } = this.#status.settings;
    const android = source.kind === 'android';
    const change = (part) => this.#send({ do: 'ajustes', settings: { source: { ...source, ...part } } });
    const where = el('div', { class: 'modos claro', role: 'group', 'aria-label': 'Dónde está la partida' },
      [['pantalla', 'En este ordenador'], ['android', 'En un móvil Android']].map(([kind, text]) => el('button', {
        type: 'button', 'aria-pressed': String(source.kind === kind), onclick: () => change({ kind, region: null }),
      }, text)));
    const start = el('button', { type: 'button', class: 'principal', onclick: () => {
      start.disabled = true;
      start.textContent = 'Preparando los ojos…';
      this.#send({ do: 'empezar' });
    } }, 'Empezar a mirar');
    return sheet('¿Dónde está la partida?', where,
      android ? this.#phones(source, change) : this.#screens(source, change),
      el('p', { class: 'parte', role: 'status' }),
      el('div', { class: 'pie' }, start,
        el('button', { type: 'button', class: 'secundario', onclick: () => this.#openSettings() }, 'Ajustes')),
      el('p', { class: 'comentario' }, 'Al empezar solo mira y te dice qué haría. Para que pulse los botones, enciéndelo después.'));
  }

  #phones(source, change) {
    const devices = this.#sources?.devices || [];
    const again = el('button', { type: 'button', class: 'secundario', onclick: () => this.#send({ do: 'fuentes' }) }, 'Buscar otra vez');
    if (!devices.length) {
      return el('div', { class: 'bloque' },
        el('p', {}, this.#sources ? 'No veo ningún móvil. Para conectarlo:' : 'Buscando móviles…'),
        el('ol', { class: 'pasos' },
          el('li', {}, 'En el móvil, abre Ajustes, Información del teléfono, y toca siete veces «Número de compilación».'),
          el('li', {}, 'Vuelve a Ajustes, entra en «Opciones para desarrolladores» y activa «Depuración USB».'),
          el('li', {}, 'Conéctalo con el cable y acepta el permiso que aparece en el móvil.')),
        el('div', { class: 'pie' }, again));
    }
    return el('div', { class: 'bloque' },
      el('div', { class: 'lista-elegir' }, devices.map((d) => el('button', {
        type: 'button', 'aria-pressed': String(source.serial === d.serial || (!source.serial && devices.length === 1)),
        disabled: !d.ready, onclick: () => change({ serial: d.serial }),
      }, el('b', {}, d.name), el('span', {}, d.ready ? 'Listo' : 'Acepta el permiso en el móvil')))),
      el('div', { class: 'pie' }, again));
  }

  #screens(source, change) {
    const monitors = this.#sources?.monitors || [];
    const problem = this.#sources?.problem;
    if (problem) return el('p', { class: 'parte malo' }, problem);
    const chosen = source.region
      ? `Zona elegida: ${Math.round(source.region[2] * 100)} % de ancho por ${Math.round(source.region[3] * 100)} % de alto.`
      : 'Ahora mira la pantalla entera. Va mejor si le señalas la ventana de la partida.';
    const button = el('button', { type: 'button', class: 'secundario', onclick: () => this.#chooseRegion(source, change, button) }, source.region ? 'Cambiar la zona' : 'Señalar la ventana');
    return el('div', { class: 'bloque' },
      monitors.length > 1 && el('label', { class: 'campo' }, el('span', {}, 'Pantalla'),
        el('select', { onchange: (e) => change({ monitor: Number(e.target.value), region: null }) },
          monitors.map((m) => el('option', { value: m.id, selected: m.id === source.monitor }, `Pantalla ${m.id} (${m.width} × ${m.height})`)))),
      el('p', {}, chosen),
      el('div', { class: 'pie' }, button,
        source.region && el('button', { type: 'button', class: 'secundario', onclick: () => change({ region: null }) }, 'Usar la pantalla entera')));
  }

  /** Da unos segundos para poner delante la app, hace una foto y deja señalar la ventana con el ratón. */
  async #chooseRegion(source, change, button) {
    button.disabled = true;
    for (let left = 3; left > 0; left--) {
      button.textContent = `Pon delante la partida: ${left}`;
      await new Promise((done) => setTimeout(done, 1000));
    }
    button.textContent = 'Mirando…';
    const query = new URLSearchParams({ kind: source.kind, monitor: source.monitor, t: Date.now() });
    const answer = await fetch(`/api/pantalla.jpg?${query}`);
    if (!answer.ok) {
      this.#draw();
      this.#say(await answer.text(), true);
      return;
    }
    const region = await pickRegion(URL.createObjectURL(await answer.blob()), {
      title: 'Señala la ventana de la partida', hint: 'Arrastra de una esquina a la otra. Deja fuera esta página y lo que no sea la mesa.', start: source.region,
    });
    if (region) change({ region });
    else this.#draw();
  }

  // --- En marcha ---------------------------------------------------------------------------------

  #buildLive() {
    const toggle = el('input', { type: 'checkbox', role: 'switch', id: 'farol-piloto', onchange: () => this.#send({ do: 'jugar', on: toggle.checked }) });
    const ui = this.#ui = {
      toggle,
      table: el('div', { class: 'mesa' }),
      guide: el('p', { class: 'guia', role: 'status' }),
      margin: el('div', { class: 'cuenta', hidden: true }, el('span')),
      notes: el('ul', { class: 'avisos' }),
      thinking: el('div', { class: 'papel pensar' }),
      picture: el('img', { alt: 'Lo que ve Farol ahora mismo' }),
      marks: svg('svg', { 'aria-hidden': 'true' }),
      sight: el('p', { class: 'comentario' }),
    };
    const lamp = el('label', { class: 'interruptor' }, toggle, el('span', { class: 'palanca' }, icon('i-farol')), el('span', {}, 'Que juegue Farol'));
    this.#root.replaceChildren(el('div', { class: 'partida' },
      el('div', { class: 'juego' }, ui.table, el('div', { class: 'mandos' }, ui.guide, ui.margin, ui.notes,
        el('div', { class: 'fila-farol' }, lamp,
          el('button', { type: 'button', class: 'discreto', onclick: () => this.#send({ do: 'parar' }) }, 'Terminar'),
          el('button', { type: 'button', class: 'discreto', 'aria-label': 'Ajustes del piloto', onclick: () => this.#openSettings() }, icon('i-ajustes'))),
        el('p', { class: 'parte', role: 'status' }))),
      el('aside', { class: 'cuaderno' }, ui.thinking,
        el('div', { class: 'papel vista-app' }, el('h3', {}, 'Lo que ve'), el('div', { class: 'mirilla' }, ui.picture, ui.marks), ui.sight,
          el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#send({ do: 'guardar' }) }, 'Guardar captura'))))));
    this.#table = this.#makeTable(ui.table);
    this.#frame = { shown: -1, loading: false };
    this.#decision = null;
    ui.picture.addEventListener('load', () => { this.#frame.loading = false; this.#drawPicture(); });
    ui.picture.addEventListener('error', () => { this.#frame.loading = false; });
  }

  #drawLive() {
    const p = this.#pilot;
    if (!p || !this.#table) return;
    const ui = this.#ui;
    ui.toggle.checked = p.playing;
    this.#root.classList.toggle('encendido', p.playing);
    ui.guide.textContent = p.message;
    ui.guide.classList.toggle('aviso', ALARM.includes(p.phase));
    ui.notes.replaceChildren(...(p.notes || []).map((n) => el('li', {}, n)));

    const counting = p.phase === 'a punto' && p.margin > 0;
    if (counting === ui.margin.hidden) {
      ui.margin.hidden = !counting;
      if (counting) ui.margin.firstChild.animate([{ scale: '1 1' }, { scale: '0 1' }], { duration: p.margin * 1000, fill: 'forwards' });
    }
    this.#table.render(p.situation ? scene(p) : { ...plainScene, message: p.phase === 'ciego' ? 'No veo la partida' : '' });
    const decision = p.decision && JSON.stringify(p.decision);
    if (decision !== this.#decision) {
      this.#decision = decision;
      if (p.decision) renderDecision(ui.thinking, p.decision);
    }
    if (!ui.thinking.firstChild) ui.thinking.replaceChildren(...idle());
    this.#drawPicture();
    this.#warn(p.playing && ALARM.includes(p.phase));
  }

  /** La captura se pide solo cuando ha terminado de llegar la anterior. */
  #drawPicture() {
    const p = this.#pilot;
    const { picture, marks, sight } = this.#ui;
    if (!this.#frame.loading && p.frame !== this.#frame.shown) {
      this.#frame = { shown: p.frame, loading: true };
      picture.src = `/api/captura.jpg?v=${p.frame}`;
    }
    const [w, h] = p.size;
    if (!w) return;
    marks.setAttribute('viewBox', `0 0 ${w} ${h}`);
    const text = Math.max(w, h) / 45;
    marks.replaceChildren(...p.seen.flatMap((b) => {
      const label = svg('text', { x: b.x, y: b.y - text * 0.3, 'font-size': text });
      label.textContent = b.kind === 'carta' ? (b.text === '??' ? '' : pretty(b.text)) : b.kind === 'boton' ? '' : b.text;
      return [svg('rect', { x: b.x, y: b.y, width: b.w, height: b.h, class: b.kind }), label];
    }));
    const cards = p.seen.filter((b) => b.kind === 'carta' && b.text !== '??').length;
    sight.textContent = cards ? `Seguridad de la lectura: ${Math.round(p.confidence * 100)} %.` : 'No veo cartas boca arriba.';
  }

  /** Un aviso sonoro corto, porque la persona estará mirando la app y no esta página. */
  #warn(on) {
    if (on && !this.#alarmed && store.get('piloto.sonido', true)) beep();
    this.#alarmed = on;
  }

  // --- Ajustes ------------------------------------------------------------------------------------

  #openSettings() {
    const s = structuredClone(this.#status.settings);
    const { marks } = this.#status;
    const number = (label, value, hint, set) => el('label', { class: 'campo' }, el('span', {}, label),
      el('input', { type: 'text', inputmode: 'decimal', value: value ?? '', placeholder: hint, onchange: (e) => set(parseNumber(e.target.value)) }));
    const blinds = s.blinds ? [...s.blinds] : [null, null];
    const pick = (label, value, choices, set) => el('label', { class: 'campo' }, el('span', {}, label),
      el('select', { onchange: (e) => set(e.target.value) }, choices.map(([v, t]) => el('option', { value: v, selected: String(v) === String(value) }, t))));
    let sound = store.get('piloto.sonido', true);

    const markRow = (name, label, help) => {
      const row = el('div', { class: 'campo' });
      const draw = () => row.replaceChildren(el('span', {}, label), el('small', {}, help), el('div', { class: 'pie' },
        el('button', { type: 'button', class: 'secundario', disabled: !this.#status.running, onclick: async () => {
          const region = await pickRegion(`/api/captura.jpg?v=${Date.now()}`, { title: label, hint: 'Rodéala con el ratón.', start: marks[name] });
          if (region) { marks[name] = region; this.#send({ do: 'marcar', name, region }); draw(); }
        } }, marks[name] ? 'Volver a señalarla' : 'Señalarla'),
        marks[name] && el('button', { type: 'button', class: 'secundario', onclick: () => { marks[name] = null; this.#send({ do: 'marcar', name, region: null }); draw(); } }, 'Quitarla')));
      draw();
      return row;
    };

    const form = el('form', { method: 'dialog', class: 'formulario' },
      el('fieldset', {}, el('legend', {}, 'Ciegas'), el('p', { class: 'comentario' }, 'Déjalas en blanco y Farol las leerá de la mesa.'),
        el('div', { class: 'dos' }, number('Pequeña', blinds[0], 'Automática', (v) => { blinds[0] = v; }), number('Grande', blinds[1], 'Automática', (v) => { blinds[1] = v; }))),
      pick('Margen para frenarlo antes de pulsar', s.margin, [[0, 'Ninguno'], [1, '1 segundo'], [1.5, '1,5 segundos'], [3, '3 segundos'], [5, '5 segundos']], (v) => { s.margin = Number(v); }),
      pick('Si no lo ve claro', s.when_unsure, [['avisar', 'Avisarme y no tocar nada'], ['pasar', 'Pasar o retirarse']], (v) => { s.when_unsure = v; }),
      el('fieldset', {}, el('legend', {}, 'Cuándo parar'),
        el('div', { class: 'dos' }, number('Al perder, en ciegas', s.stop_loss, 'Sin límite', (v) => { s.stop_loss = v; }), number('Al jugar, en manos', s.max_hands, 'Sin límite', (v) => { s.max_hands = v; }))),
      el('fieldset', {}, el('legend', {}, 'Para subir la cantidad que quiera'),
        el('p', { class: 'comentario' }, this.#status.running ? 'Sin esto, Farol solo puede usar las cantidades que ya traen los botones.' : 'Podrás señalarlas cuando esté mirando la mesa, en tu turno.'),
        markRow('amount_field', 'Casilla para escribir la apuesta', 'Donde la app deja teclear una cantidad.'),
        markRow('slider', 'Barra para subir la apuesta', 'El carril entero, de punta a punta.')),
      el('label', { class: 'casilla' }, el('input', { type: 'checkbox', checked: sound, onchange: (e) => { sound = e.target.checked; } }), el('span', {}, 'Avisarme con un sonido si se atasca')),
      el('div', { class: 'pie' }, el('button', { type: 'submit', class: 'principal' }, 'Guardar')));
    form.addEventListener('submit', () => {
      store.set('piloto.sonido', sound);
      this.#send({ do: 'ajustes', settings: { ...s, blinds: blinds[0] && blinds[1] ? blinds : null } });
    });
    openDialog('Ajustes del piloto', form);
  }
}

// --- Piezas ---------------------------------------------------------------------------------------

const sheet = (title, ...content) => el('div', { class: 'papel hoja preparar' }, el('h2', {}, title), ...content);

/** Lo que se ve en la página publicada, sin el programa detrás. */
const remote = () => sheet('El piloto necesita el programa',
  el('p', {}, 'Para jugar en tu app, Farol tiene que ver la pantalla y mover el ratón, y eso una página web no puede hacerlo. Con el programa en tu ordenador, esta sección sirve para que mire la mesa, te diga en directo qué haría y, si lo enciendes, pulse los botones por ti.'),
  el('h3', {}, 'Cómo ponerlo en marcha'),
  el('ol', { class: 'pasos' },
    el('li', {}, 'Descarga el proyecto desde tu GitHub en el ordenador (botón «Code», «Download ZIP») y descomprímelo.'),
    el('li', {}, 'Abre INICIAR.bat en Windows, o iniciar.command en Mac. La primera vez tarda unos minutos.'),
    el('li', {}, 'Se abrirá esta misma página con el piloto listo: dile dónde está la partida y enciende Farol.')),
  el('p', {}, 'Si la app está en un móvil Android, conéctalo por cable. Si está en un iPhone, hace falta un Mac con la función Duplicación del iPhone.'),
  el('p', {}, 'Mientras tanto puedes usar el ', el('a', { href: '#consejero' }, 'Consejero'), ': le cuentas la mano y te dice qué hacer.'));

function scene({ situation: { hand, view }, decision, phase }) {
  const label = decision && ['a punto', 'pulsando', 'consejo'].includes(phase) ? decision.label : '';
  return {
    turn: view.over ? null : view.to_act,
    pot: view.pot,
    message: '',
    board: hand.board,
    seats: view.players.map((p, i) => ({
      name: p.name, stack: p.stack, bet: view.over ? 0 : p.bet, folded: p.folded, allIn: p.all_in, dealer: i === hand.button,
      cards: i === 0 ? hand.players[0].cards : null, won: 0, made: i === 0 ? view.hand : '', note: i === 0 ? label : '',
    })),
  };
}

const pretty = (code) => code.replace('T', '10').replace('s', '♠').replace('h', '♥').replace('d', '♦').replace('c', '♣');

function beep() {
  try {
    const audio = new AudioContext();
    const [tone, volume] = [audio.createOscillator(), audio.createGain()];
    tone.frequency.value = 660;
    volume.gain.setValueAtTime(0.12, audio.currentTime);
    volume.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.5);
    tone.connect(volume).connect(audio.destination);
    tone.start();
    tone.stop(audio.currentTime + 0.5);
    tone.addEventListener('ended', () => audio.close());
  } catch {
    // Sin sonido no pasa nada: el aviso también está escrito.
  }
}

/** Enseña una imagen y deja rodear una zona. Devuelve [x, y, ancho, alto] de 0 a 1, o `null` si se cancela. */
function pickRegion(url, { title, hint, start = null }) {
  return new Promise((done) => {
    let region = start;
    let from = null;
    const frame = el('span', { class: 'marco', hidden: true });
    const picture = el('img', { src: url, alt: '', draggable: false });
    const area = el('div', { class: 'zona' }, picture, frame);
    const use = el('button', { type: 'button', class: 'principal', disabled: !region, onclick: () => dialog.close('usar') }, 'Usar esta zona');
    const draw = () => {
      frame.hidden = !region;
      use.disabled = !region;
      if (region) ['left', 'top', 'width', 'height'].forEach((k, i) => { frame.style[k] = `${region[i] * 100}%`; });
    };
    const at = (e) => {
      const r = picture.getBoundingClientRect();
      return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map((v) => Math.min(1, Math.max(0, v)));
    };
    area.addEventListener('pointerdown', (e) => { from = at(e); area.setPointerCapture(e.pointerId); e.preventDefault(); });
    area.addEventListener('pointermove', (e) => {
      if (!from) return;
      const to = at(e);
      const box = [Math.min(from[0], to[0]), Math.min(from[1], to[1]), Math.abs(to[0] - from[0]), Math.abs(to[1] - from[1])];
      if (box[2] > 0.004 && box[3] > 0.004) region = box.map((v) => Math.round(v * 1e4) / 1e4);
      draw();
    });
    for (const end of ['pointerup', 'pointercancel']) area.addEventListener(end, () => { from = null; });
    const dialog = openDialog(title, el('div', { class: 'elegir' }, el('p', {}, hint), area, el('div', { class: 'pie' }, use)), { wide: true });
    dialog.classList.add('enorme');
    dialog.addEventListener('close', () => {
      if (url.startsWith('blob:')) URL.revokeObjectURL(url);
      done(dialog.returnValue === 'usar' ? region : null);
    });
    draw();
  });
}

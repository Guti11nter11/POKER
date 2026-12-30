// «En directo»: tu partida de verdad. El programa del ordenador mira tu app de póker y aquí se ve la
// mesa, lo que Farol calcula mientras simula y qué haría. En manual clicas tú; en automático, clica él.

import { Analysis } from './analysis.js';
import { modeSwitch } from './mode.js';
import { style, styleBar } from './style.js';
import { $, el, icon, openDialog, parseNumber, store, svg } from './util.js';

const LOCAL = ['127.0.0.1', 'localhost'].includes(location.hostname);
/** Momentos en los que hace falta que la persona mire. */
const ALARM = ['duda', 'atascado', 'ciego'];
/** Momentos en los que la jugada de Farol ya está decidida. */
const DECIDED = ['consejo', 'a punto', 'pulsando'];

const plainScene = { turn: null, pot: 0, message: '', board: [], seats: [{ name: 'Tú', stack: 0, bet: 0, cards: [null, null] }] };

export class Live {
  #root; #makeTable; #ui = {}; #table = null; #sheet = null;
  #socket = null; #retry = 0;
  #status = null; #sources = null; #pilot = null;
  /** Modo elegido antes de sentarse. Siempre se empieza en manual. */
  #auto = false;
  #floating = null;
  #style = styleBar();
  #frame = { shown: -1, loading: false };
  #alarmed = false; #said = null; #drawn = null;
  onHistory = () => {};

  constructor(root, makeTable) {
    this.#root = root;
    this.#makeTable = makeTable;
    style.watch((value) => this.#send({ do: 'ajustes', settings: { style: value } }));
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
      this.#leave();
      setTimeout(() => this.#connect(), Math.min(8000, 800 * 2 ** this.#retry++));
    });
  }

  #send(order) {
    if (this.#socket?.readyState === WebSocket.OPEN) this.#socket.send(JSON.stringify(order));
  }

  #receive(message) {
    if (message.type === 'estado') {
      const before = this.#status;
      this.#status = message;
      this.#pilot = message.pilot;
      // Al conectar manda lo guardado en el programa; después, lo que se mueva en la barra.
      if (!before) style.set(message.settings.style);
      // Si solo ha cambiado la manera de jugar, la barra ya lo enseña: redibujar la soltaría de la mano.
      if (!before || message.running || shape(before) !== shape(message)) this.#draw();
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
      this.#leave();
      this.#root.replaceChildren(this.#setup());
    }
  }

  #leave() {
    this.#table = null;
    this.#root.classList.remove('encendido');
    this.#floating?.close();
  }

  // --- Antes de sentarse --------------------------------------------------------------------------

  #setup() {
    const { source } = this.#status.settings;
    const change = (part) => this.#send({ do: 'ajustes', settings: { source: { ...source, ...part } } });
    const mode = modeSwitch('modo-inicio', ['Clicas tú', 'Clica Farol'], (auto) => { this.#auto = auto; });
    mode.set(this.#auto);
    const start = el('button', { type: 'button', class: 'principal sentarse', onclick: () => {
      start.disabled = true;
      start.textContent = 'Preparando los ojos…';
      if (!this.#auto && store.get('directo.flotante', true)) this.#float();
      this.#send({ do: 'empezar', play: this.#auto });
    } }, 'Ya estoy sentado');
    const where = el('select', { id: 'donde', onchange: () => change({ kind: where.value, region: null }) },
      [['auto', 'Que la busque Farol'], ['ventana', 'En una ventana que elijo yo'], ['pantalla', 'En una zona de la pantalla'], ['android', 'En un móvil Android, por cable']]
        .map(([kind, text]) => el('option', { value: kind, selected: source.kind === kind }, text)));
    const detail = { ventana: () => this.#windows(source, change), pantalla: () => this.#screens(source, change), android: () => this.#phones(source, change) }[source.kind];
    return sheet('¿Ya estás en la mesa?',
      el('p', {}, 'Abre tu aplicación de póker, siéntate y dale al botón. Hasta entonces Farol no mira nada.'),
      mode.node, this.#style, start,
      el('p', { class: 'parte', role: 'status' }),
      el('label', { class: 'campo', for: 'donde' }, el('span', {}, 'Dónde está la partida'), where),
      detail?.(),
      el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#openSettings() }, 'Ajustes')));
  }

  /** Ventanas abiertas en el ordenador, para elegir la de la partida. */
  #windows(source, change) {
    return el('div', { class: 'bloque' },
      this.#windowList(this.#sources?.windows || [], source.window, (window) => change({ kind: 'ventana', window })),
      el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#send({ do: 'fuentes' }) }, 'Actualizar la lista')));
  }

  #windowList(windows, chosen, onPick) {
    if (!windows.length) return el('p', { class: 'comentario' }, 'No veo ninguna ventana abierta. Abre la aplicación de póker y actualiza la lista.');
    return el('div', { class: 'lista-elegir' }, windows.map((w) => el('button', {
      type: 'button', 'aria-pressed': String(chosen?.title === w.title && chosen?.app === w.app), onclick: () => onPick({ title: w.title, app: w.app }),
    }, el('b', {}, w.title), el('span', {}, w.app))));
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
    const ui = this.#ui = {
      table: el('div', { class: 'mesa' }),
      order: el('p', { class: 'orden' }),
      guide: el('p', { class: 'guia', role: 'status' }),
      margin: el('div', { class: 'cuenta', hidden: true }, el('span')),
      notes: el('ul', { class: 'avisos' }),
      windows: el('div', { class: 'papel hoja', hidden: true }),
      mode: modeSwitch('modo-directo', ['Clicas tú', 'Clica Farol'], (auto) => this.#play(auto)),
      thinking: el('div', { class: 'papel pensar' }),
      picture: el('img', { alt: 'Lo que ve Farol ahora mismo' }),
      marks: svg('svg', { 'aria-hidden': 'true' }),
      sight: el('p', { class: 'comentario' }),
    };
    this.#root.replaceChildren(el('div', { class: 'partida' },
      el('div', { class: 'juego' }, ui.table, el('div', { class: 'mandos' }, ui.order, ui.guide, ui.margin, ui.notes, ui.windows, ui.mode.node, this.#style,
        el('div', { class: 'fila-farol' },
          el('button', { type: 'button', class: 'discreto levantarse', onclick: () => this.#send({ do: 'parar' }) }, 'Me levanto'),
          canFloat && el('button', { type: 'button', class: 'discreto', onclick: () => this.#float() }, 'Ventana flotante'),
          el('button', { type: 'button', class: 'discreto', 'aria-label': 'Ajustes', onclick: () => this.#openSettings() }, icon('i-ajustes'))),
        el('p', { class: 'parte', role: 'status' }))),
      el('aside', { class: 'cuaderno' }, ui.thinking,
        el('div', { class: 'papel vista-app' }, el('h3', {}, 'Lo que ve'), el('div', { class: 'mirilla' }, ui.picture, ui.marks), ui.sight,
          el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#send({ do: 'guardar' }) }, 'Guardar captura'))))));
    this.#table = this.#makeTable(ui.table);
    this.#sheet = new Analysis(ui.thinking);
    this.#frame = { shown: -1, loading: false };
    this.#drawn = this.#said = null;
    ui.picture.addEventListener('load', () => { this.#frame.loading = false; this.#drawPicture(); });
    ui.picture.addEventListener('error', () => { this.#frame.loading = false; });
  }

  #play(on) {
    this.#auto = on;
    this.#send({ do: 'jugar', on });
  }

  #drawLive() {
    const p = this.#pilot;
    if (!p || !this.#table) return;
    const ui = this.#ui;
    const { analysis } = p;
    this.#auto = p.playing;
    ui.mode.set(p.playing);
    this.#root.classList.toggle('encendido', p.playing);
    const order = analysis?.action && !p.busy && DECIDED.includes(p.phase) ? analysis.label : '';
    ui.order.textContent = order;
    ui.guide.textContent = p.message;
    ui.guide.classList.toggle('aviso', ALARM.includes(p.phase));
    ui.notes.replaceChildren(...(p.notes || []).map((n) => el('li', {}, n)));

    const counting = p.phase === 'a punto' && p.margin > 0;
    if (counting === ui.margin.hidden) {
      ui.margin.hidden = !counting;
      if (counting) ui.margin.firstChild.animate([{ scale: '1 1' }, { scale: '0 1' }], { duration: p.margin * 1000, fill: 'forwards' });
    }
    this.#table.render(p.situation ? scene(p) : plainScene);
    this.#drawAnalysis(p);
    this.#drawSearch(p);
    this.#floating?.update(p, order);
    this.#drawPicture();
    this.#warn(p.playing && ALARM.includes(p.phase));
    if (order && !p.playing && order !== this.#said && store.get('directo.voz', false)) speak(order);
    this.#said = order;
  }

  #drawAnalysis({ analysis, busy, phase }) {
    if (!analysis) {
      if (this.#drawn !== '') this.#sheet.replace(...waiting());
      this.#drawn = '';
      return;
    }
    // El estado llega muchas veces por segundo y casi siempre trae el mismo análisis.
    const key = `${analysis.samples} ${analysis.equity} ${analysis.label} ${busy} ${phase === 'esperando'}`;
    if (key === this.#drawn) return;
    this.#drawn = key;
    this.#sheet.show(analysis, { busy, title: phase === 'esperando' ? 'Esperando tu turno' : analysis.label });
  }

  /** Mientras Farol busca la partida, se le puede decir en qué ventana está. */
  #drawSearch({ phase, windows }) {
    const { windows: box } = this.#ui;
    const show = phase === 'buscando' && Boolean(windows?.length);
    const key = show ? JSON.stringify(windows) : '';
    if (box.dataset.lista === key) return;
    box.dataset.lista = key;
    box.hidden = !show;
    if (!show) return;
    box.replaceChildren(el('h3', {}, '¿En cuál está?'), this.#windowList(windows, null, (window) => {
      this.#send({ do: 'ajustes', settings: { source: { ...this.#status.settings.source, kind: 'ventana', window } } });
    }));
  }

  // --- Ventana flotante ---------------------------------------------------------------------------

  /** Abre una ventanita que se queda siempre encima de las demás, con lo justo para jugar mirando la app. */
  async #float() {
    if (!canFloat || this.#floating) return;
    let pip;
    try {
      pip = await documentPictureInPicture.requestWindow({ width: 340, height: 480 });
    } catch {
      return; // El navegador no la permite ahora; todo sigue en la página.
    }
    store.set('directo.flotante', true);
    const page = pip.document;
    page.documentElement.lang = 'es';
    page.title = document.title;
    page.head.append(el('meta', { charset: 'utf-8' }), el('link', { rel: 'stylesheet', href: $('link[rel=stylesheet]').href }));
    page.body.className = 'flotante';
    const order = el('p', { class: 'orden' });
    const guide = el('p', { class: 'guia', role: 'status' });
    const paper = el('div', { class: 'papel pensar' });
    const mode = modeSwitch('modo-flotante', ['Clicas tú', 'Clica Farol'], (auto) => this.#play(auto));
    const sheet = new Analysis(paper, { compact: true });
    // Los símbolos de las cartas y los iconos viven en la página principal: aquí hace falta una copia.
    page.body.append($('svg').cloneNode(true), order, guide, paper, mode.node,
      el('button', { type: 'button', class: 'discreto', onclick: () => this.#send({ do: 'parar' }) }, 'Me levanto'));
    let leaving = false;
    this.#floating = {
      close: () => { leaving = true; pip.close(); },
      update: (p, text) => {
        page.body.classList.toggle('encendido', p.playing);
        order.textContent = text || (p.analysis && !p.analysis.action ? 'Espera' : '');
        guide.textContent = p.message;
        guide.classList.toggle('aviso', ALARM.includes(p.phase));
        mode.set(p.playing);
        paper.hidden = !p.analysis;
        if (p.analysis) sheet.show(p.analysis, { busy: p.busy, title: '' });
      },
    };
    guide.textContent = 'Pon delante la partida. Esta ventanita se queda encima: déjala donde no tape la mesa.';
    paper.hidden = true;
    pip.addEventListener('pagehide', () => {
      this.#floating = null;
      // Si la ha cerrado la persona, no se vuelve a abrir sola la próxima vez.
      if (!leaving) store.set('directo.flotante', false);
    });
    if (this.#pilot) this.#drawLive();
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
    if (on && !this.#alarmed && store.get('directo.sonido', true)) beep();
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
    let sound = store.get('directo.sonido', true);
    let voice = store.get('directo.voz', false);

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
      el('label', { class: 'casilla' }, el('input', { type: 'checkbox', checked: voice, onchange: (e) => { voice = e.target.checked; } }), el('span', {}, 'En manual, decirme la jugada en voz alta')),
      pick('En automático, margen para frenarlo antes de pulsar', s.margin, [[0, 'Ninguno'], [1, '1 segundo'], [1.5, '1,5 segundos'], [3, '3 segundos'], [5, '5 segundos']], (v) => { s.margin = Number(v); }),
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
      store.set('directo.sonido', sound);
      store.set('directo.voz', voice);
      this.#send({ do: 'ajustes', settings: { ...s, blinds: blinds[0] && blinds[1] ? blinds : null } });
    });
    openDialog('Ajustes de la partida', form);
  }
}

/** Un estado sin la manera de jugar, para saber si ha cambiado algo más. */
const shape = (status) => JSON.stringify({ ...status, settings: { ...status.settings, style: null } });

// --- Piezas ---------------------------------------------------------------------------------------

const sheet = (title, ...content) => el('div', { class: 'papel hoja preparar' }, el('h2', {}, title), ...content);

/** Lo que se ve en la página publicada, sin el programa detrás. */
const remote = () => sheet('Para tu partida de verdad hace falta el programa',
  el('p', {}, 'Farol tiene que ver la pantalla de tu ordenador, y eso una página web no puede hacerlo. Con el programa instalado, en esta sección le das a «Ya estoy sentado» y eliges: en manual te dice qué hacer y clicas tú; en automático clica él. Siempre verás aquí la mesa y el análisis en directo.'),
  el('h3', {}, 'Cómo ponerlo en marcha'),
  el('ol', { class: 'pasos' },
    el('li', {}, 'En el ordenador, descarga Farol y descomprime la carpeta.'),
    el('li', {}, 'Abre INICIAR.bat en Windows, o iniciar.command en Mac. La primera vez tarda unos minutos.'),
    el('li', {}, 'Se abrirá esta misma página. Entra en tu partida y dale a «Ya estoy sentado».')),
  el('p', {}, 'Mientras tanto puedes ', el('a', { href: '#jugar' }, 'jugar contra la máquina'), ' o contarle una mano ', el('a', { href: '#mano' }, 'a mano'), '.'));

const waiting = () => [el('header', {}, el('h2', {}, 'Lo que piensa Farol')),
  el('p', {}, 'En cuanto vea tus cartas, aquí irán saliendo las simulaciones: cuántas veces ganas, cuánto rinde cada jugada y qué pueden llevar los demás.')];

const canFloat = 'documentPictureInPicture' in window;

function speak(text) {
  if (!('speechSynthesis' in window)) return;
  const phrase = new SpeechSynthesisUtterance(text.replace('All-in', 'Todo dentro'));
  phrase.lang = 'es-ES';
  speechSynthesis.cancel();
  speechSynthesis.speak(phrase);
}

function scene({ situation: { hand, view }, analysis, busy, phase }) {
  const label = analysis?.action && !busy && DECIDED.includes(phase) ? analysis.label : '';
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

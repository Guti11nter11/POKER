// «En directo»: tu partida de verdad, en la otra pantalla. Aquí se ve la mesa, lo que Farol calcula
// mientras simula, qué haría y qué tal ha sido lo que has hecho. Juegas siempre tú.

import { Analysis, judge } from './analysis.js';
import { style, styleBar } from './style.js';
import { $, el, icon, money as chips, openDialog, parseNumber, store, svg } from './util.js';

const LOCAL = ['127.0.0.1', 'localhost'].includes(location.hostname);
/** Momentos en los que hace falta que la persona mire. */
const ALARM = ['duda', 'ciego', 'fallo'];
/** Estados en los que hay una acción estimada: provisional mientras piensa o estable al terminar. */
const ADVICE_PHASES = ['pensando', 'consejo'];

/** «TE TOCA · igualar cuesta 400»: se enseña siempre en tu turno, haya consejo o no. */
function turnLine(p, advised) {
  const cost = p.to_call > 0 ? ` · igualar cuesta ${chips(p.to_call)}` : p.to_call === 0 ? ' · puedes pasar' : '';
  return `TE TOCA${cost}${advised ? '' : ' · sin consejo'}`;
}

/** En tu turno, si Farol no entiende la mano, lo dice claro: mejor ningún consejo que uno con datos malos. */
function withoutAdvice(message) {
  return `${message || 'No entiendo la mano.'} En esta jugada no te fíes de Farol: decide tú.`;
}

const plainScene = { turn: null, pot: 0, message: '', board: [], seats: [{ name: 'Tú', stack: 0, bet: 0, cards: [null, null] }] };

export class Live {
  #root; #makeTable; #ui = {}; #table = null; #sheet = null;
  #socket = null; #retry = 0;
  #status = null; #sources = null; #asked = false; #pilot = null; #calibrated = null;
  #floating = null;
  #style = styleBar();
  #frame = { shown: -1, loading: false };
  #alarmed = ''; #said = null; #drawn = null;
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
    socket.addEventListener('open', () => { this.#retry = 0; this.#asked = false; });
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
    } else if (message.type === 'calibracion') {
      if (this.#status) this.#status.calibration = message.calibration;
      this.#drawCalibration(message.calibration);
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
    // Buscar pantallas y móviles tarda: solo se hace si van a servir.
    if (source.kind !== 'conexion' && !this.#asked) {
      this.#asked = true;
      this.#send({ do: 'fuentes' });
    }
    const start = el('button', { type: 'button', class: 'principal sentarse', onclick: () => {
      start.disabled = true;
      start.textContent = 'Preparando…';
      if (store.get('directo.flotante', true)) this.#float();
      this.#send({ do: 'empezar' });
    } }, 'Ya estoy sentado');
    const where = el('select', { id: 'donde', onchange: () => change({ kind: where.value, region: null }) },
      [['conexion', 'En la página de un amigo, conectada con Farol'], ['pantalla', 'En una zona de la pantalla'], ['android', 'En un móvil Android, por cable']]
        .map(([kind, text]) => el('option', { value: kind, selected: source.kind === kind }, text)));
    const detail = { conexion: () => this.#page(source, change), pantalla: () => this.#screens(source, change), android: () => this.#phones(source, change) }[source.kind];
    return sheet('¿Ya estás en la mesa?',
      el('p', {}, 'Entra en la partida, siéntate y dale al botón. Juegas tú; Farol te recomienda aquí, en la otra pantalla.'),
      this.#style, start,
      el('p', { class: 'parte', role: 'status' }),
      el('label', { class: 'campo', for: 'donde' }, el('span', {}, 'Dónde está la partida'), where),
      detail?.(),
      el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#openSettings() }, 'Ajustes')));
  }

  /** La dirección de la página donde se juega: solo esa podrá hablar con Farol. */
  #page(source, change) {
    return el('div', { class: 'bloque' },
      el('label', { class: 'campo' }, el('span', {}, 'Dirección de la página'),
        el('input', { type: 'text', inputmode: 'url', placeholder: 'https://', value: source.page || '', onchange: (e) => change({ page: e.target.value }) })),
      el('p', { class: 'comentario' }, 'Quien la programa tiene que conectarla antes con Farol, siguiendo las instrucciones de docs/conexion.md. En la mesa, todos verán que juegas con ayuda.'));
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
      : 'Ahora mira la pantalla entera. Va mejor si recortas la zona donde se juega.';
    const button = el('button', { type: 'button', class: 'secundario', onclick: () => this.#chooseRegion(source, change, button) }, source.region ? 'Cambiar la zona' : 'Seleccionar zona de la mesa');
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
      turn: el('p', { class: 'turno', role: 'alert', hidden: true }),
      adviceStatus: el('p', { class: 'estado-consejo', role: 'status', 'aria-live': 'polite', hidden: true }),
      order: el('p', { class: 'orden', 'aria-live': 'polite' }),
      guide: el('p', { class: 'guia', role: 'status' }),
      review: el('p', { class: 'guia repaso', hidden: true }),
      notes: el('ul', { class: 'avisos' }),
      thinking: el('div', { class: 'papel pensar' }),
      picture: el('img', { alt: 'Lo que ve Farol ahora mismo' }),
      marks: svg('svg', { 'aria-hidden': 'true' }),
      sight: el('p', { class: 'comentario' }),
      calibration: el('div', { class: 'papel calibracion' }),
    };
    this.#root.replaceChildren(el('div', { class: 'partida' },
      el('div', { class: 'juego' }, ui.table, el('div', { class: 'mandos' }, ui.turn, ui.adviceStatus, ui.order, ui.guide, ui.review, ui.notes, this.#style,
        el('div', { class: 'fila-farol' },
          el('button', { type: 'button', class: 'discreto levantarse', onclick: () => this.#send({ do: 'parar' }) }, 'Me levanto'),
          canFloat && el('button', { type: 'button', class: 'discreto', onclick: () => this.#float() }, 'Ventana flotante'),
          el('button', { type: 'button', class: 'discreto', 'aria-label': 'Ajustes', onclick: () => this.#openSettings() }, icon('i-ajustes'))),
        el('p', { class: 'parte', role: 'status' }))),
      el('aside', { class: 'cuaderno' }, ui.thinking,
        this.#status.settings.source.kind !== 'conexion' && el('div', { class: 'papel vista-app' }, el('h3', {}, 'Lo que ve'), el('div', { class: 'mirilla' }, ui.picture, ui.marks), ui.sight,
          el('div', { class: 'pie' }, el('button', { type: 'button', class: 'secundario', onclick: () => this.#send({ do: 'guardar' }) }, 'Guardar captura'))),
        this.#status.settings.source.kind !== 'conexion' && ui.calibration)));
    this.#calibrated = null;
    this.#drawCalibration(this.#status.calibration);
    this.#table = this.#makeTable(ui.table);
    this.#sheet = new Analysis(ui.thinking);
    this.#frame = { shown: -1, loading: false };
    this.#drawn = this.#said = null;
    ui.picture.addEventListener('load', () => { this.#frame.loading = false; this.#drawPicture(); });
    ui.picture.addEventListener('error', () => { this.#frame.loading = false; });
  }

  #drawLive() {
    const p = this.#pilot;
    if (!p || !this.#table) return;
    const ui = this.#ui;
    const { analysis } = p;
    this.#root.classList.add('encendido');
    const hasAdvice = Boolean(analysis?.action && ADVICE_PHASES.includes(p.phase));
    const stable = Boolean(analysis?.settled);
    const provisional = hasAdvice && (p.busy || !stable);
    const order = hasAdvice ? analysis.label : '';
    ui.adviceStatus.hidden = !hasAdvice;
    ui.adviceStatus.textContent = !hasAdvice ? ''
      : p.busy ? 'ESTIMACIÓN PROVISIONAL · SE ESTÁ AFINANDO'
        : stable ? 'RECOMENDACIÓN ESTABLE'
          : 'MEJOR ESTIMACIÓN · QUEDA INCERTIDUMBRE';
    ui.adviceStatus.classList.toggle('provisional', provisional);
    ui.order.textContent = order;
    ui.order.classList.toggle('provisional', provisional);
    ui.turn.hidden = !p.turn;
    ui.turn.textContent = turnLine(p, hasAdvice);
    ui.guide.textContent = p.turn && !hasAdvice && p.phase === 'duda' ? withoutAdvice(p.message) : hasAdvice
      ? p.busy
        ? 'Primera estimación disponible. Farol seguirá afinándola con más simulaciones.'
        : stable
          ? 'Análisis estable. Revisa las razones y las opciones comparadas.'
          : 'Se alcanzó el límite de cálculo, pero la diferencia entre opciones aún tiene incertidumbre.'
      : p.message;
    ui.guide.classList.toggle('aviso', ALARM.includes(p.phase));
    ui.notes.replaceChildren(...(p.notes || []).map((n) => el('li', {}, n)));

    const verdict = p.review && judge(p.review.analysis, p.review.action);
    ui.review.hidden = !verdict;
    ui.review.textContent = verdict ? `Tu última jugada: ${verdict.text}` : '';
    this.#table.render(p.situation ? scene({
      ...p, busy: p.busy || (hasAdvice && !stable),
    }) : plainScene);
    this.#drawAnalysis(p);
    this.#floating?.update({ ...p, message: ui.guide.textContent }, order, verdict);
    if (p.size) this.#drawPicture();
    // Suena al empezar tu turno y otra vez si Farol se rinde o pierde la mesa: la persona mira la app, no esta página.
    this.#warn(ALARM.includes(p.phase) ? 'alarma' : p.turn ? 'turno' : '');
    if (hasAdvice && stable) {
      if (order !== this.#said && store.get('directo.voz', false)) speak(order);
      this.#said = order;
    } else if (!hasAdvice) {
      this.#said = null;
    }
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
    const turn = el('p', { class: 'turno', role: 'alert', hidden: true });
    const adviceStatus = el('p', { class: 'estado-consejo', role: 'status', hidden: true });
    const order = el('p', { class: 'orden', 'aria-live': 'polite' });
    const guide = el('p', { class: 'guia', role: 'status' });
    const paper = el('div', { class: 'papel pensar' });
    const review = el('p', { class: 'guia repaso', hidden: true });
    const sheet = new Analysis(paper, { compact: true });
    // Los símbolos de las cartas y los iconos viven en la página principal: aquí hace falta una copia.
    page.body.append($('svg').cloneNode(true), turn, adviceStatus, order, guide, review, paper,
      el('button', { type: 'button', class: 'discreto', onclick: () => this.#send({ do: 'parar' }) }, 'Me levanto'));
    let leaving = false;
    this.#floating = {
      close: () => { leaving = true; pip.close(); },
      update: (p, text, verdict) => {
        page.body.classList.add('encendido');
        const hasAdvice = Boolean(text && ADVICE_PHASES.includes(p.phase));
        adviceStatus.hidden = !hasAdvice;
        const stable = Boolean(p.analysis?.settled);
        const provisional = hasAdvice && (p.busy || !stable);
        adviceStatus.textContent = !hasAdvice ? ''
          : p.busy ? 'PROVISIONAL · AFINANDO'
            : stable ? 'RECOMENDACIÓN ESTABLE' : 'ESTIMACIÓN · QUEDA INCERTIDUMBRE';
        adviceStatus.classList.toggle('provisional', provisional);
        turn.hidden = !p.turn;
        turn.textContent = turnLine(p, hasAdvice);
        order.textContent = text || (p.analysis && !p.analysis.action ? 'Espera' : '');
        order.classList.toggle('provisional', provisional);
        guide.textContent = p.message;
        guide.classList.toggle('aviso', ALARM.includes(p.phase));
        review.hidden = !verdict;
        review.textContent = verdict ? `Tu última jugada: ${verdict.text}` : '';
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

  /** Calibración automática: Farol aprende la mesa solo y la persona solo tiene que dar el visto bueno. */
  #drawCalibration(c) {
    const paper = this.#ui?.calibration;
    if (!paper || !c) return;
    const shape = JSON.stringify([c.confirmed, c.ready, c.missing, c.previous]);
    if (shape === this.#calibrated) return;
    this.#calibrated = shape;
    const button = (label, order, main = false) => el('button', { type: 'button', class: main ? 'principal' : 'secundario', onclick: () => this.#send({ do: order }) }, label);
    const picture = () => el('div', { class: 'mirilla' }, el('img', { alt: 'Captura de la mesa con las zonas que mira Farol', src: `/api/calibracion.jpg?v=${Date.now()}` }));
    const legend = el('p', { class: 'comentario' }, 'Verde: cartas. Amarillo: textos (bote, nombres, fichas y apuestas). Azul: botones. Morado: repartidor. Rojo: zonas que no mira.');
    const title = el('h3', {}, 'Calibración de la mesa');
    // Si la mesa nueva sale peor, se vuelve a la de antes (Farol guarda la última al recalibrar).
    const back = c.previous ? [button('Volver a la mesa anterior', 'calibrar_anterior')] : [];
    if (c.confirmed) {
      paper.replaceChildren(title, el('p', {}, 'Mesa aprendida y guardada: Farol mira solo esas zonas y añade solo a quien se siente. No hace falta volver a calibrar.'),
        el('div', { class: 'pie' }, ...back, button('Volver a calibrar', 'calibrar_otra')));
    } else if (c.ready) {
      paper.replaceChildren(title, el('p', {}, 'Farol ya sabe dónde está cada cosa y en unos segundos lo guardará solo. Si quieres, mira si las cajas caen en su sitio:'), picture(), legend,
        el('div', { class: 'pie' }, ...back, button('Volver a aprender', 'calibrar_otra'), button('Está bien', 'calibrar_ok', true)));
    } else {
      const missing = c.missing.length ? `Falta ver: ${c.missing.join(', ')}.` : 'Esperando una mano en la que se vea bien la mesa.';
      paper.replaceChildren(title, el('p', {}, 'Aprendiendo tu mesa. Juega con normalidad: no tienes que hacer nada.'), el('p', { class: 'comentario' }, missing),
        el('div', { class: 'pie' }, ...back, button('Empezar de cero', 'calibrar_otra')));
    }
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
    // Leer bien las cartas no basta: si la mano no cuadra, la seguridad que se enseña baja con ella.
    const read = Math.round(p.confidence * 100);
    const hand = p.grasp == null ? null : Math.round(p.grasp * 100);
    const parts = hand == null ? `lectura de la mesa ${read} %` : `lectura de la mesa ${read} %, mano ${hand} %`;
    const why = hand != null && hand < 100 && p.grasp_why ? ` ${p.grasp_why}` : '';
    sight.textContent = cards
      ? `Seguridad: ${Math.min(read, hand ?? 100)} % (${parts}).${why} Es una puntuación interna, no un porcentaje de aciertos medido.`
      : 'No veo cartas boca arriba.';
  }

  /** Un aviso sonoro corto, porque la persona estará mirando la app y no esta página. Suena cada vez que cambia
   *  a algo que pide atención («turno», «alarma»); dos seguidos, si es una alarma. */
  #warn(why) {
    if (why && why !== this.#alarmed && store.get('directo.sonido', true)) {
      beep();
      if (why === 'alarma') setTimeout(beep, 220);
    }
    this.#alarmed = why;
  }

  // --- Ajustes ------------------------------------------------------------------------------------

  #openSettings() {
    const s = structuredClone(this.#status.settings);
    const number = (label, value, hint, set) => el('label', { class: 'campo' }, el('span', {}, label),
      el('input', { type: 'text', inputmode: 'decimal', value: value ?? '', placeholder: hint, onchange: (e) => set(parseNumber(e.target.value)) }));
    const blinds = s.blinds ? [...s.blinds] : [null, null];
    let sound = store.get('directo.sonido', true);
    const choice = (label, value, options, set) => el('label', { class: 'campo' }, el('span', {}, label),
      el('select', { onchange: (e) => set(e.target.value) }, ...options.map(([v, text]) => el('option', { value: v, selected: v === value }, text))));
    const money = (s) => {
      const extra = el('div', { class: 'dos', hidden: s.money !== 'centimos' },
        choice('Fichas sin «c» ni «€»', s.stack_euros === false ? 'c' : 'e', [['e', 'Euros'], ['c', 'Céntimos']], (v) => { s.stack_euros = v === 'e'; }),
        choice('Apuestas y bote sin «c» ni «€»', s.bet_euros ? 'e' : 'c', [['e', 'Euros'], ['c', 'Céntimos']], (v) => { s.bet_euros = v === 'e'; }));
      return el('fieldset', {}, el('legend', {}, 'Unidades'),
        choice('Cómo salen las cantidades', s.money ?? 'puntos', [['puntos', 'Fichas (puntos)'], ['centimos', 'Céntimos y euros']], (v) => { s.money = v; extra.hidden = v !== 'centimos'; }),
        el('p', { class: 'comentario' }, 'En «Céntimos y euros», «c» son céntimos y «€» o con coma son euros.'), extra);
    };
    let voice = store.get('directo.voz', false);

    const form = el('form', { method: 'dialog', class: 'formulario' },
      el('fieldset', {}, el('legend', {}, 'Ciegas'), el('p', { class: 'comentario' }, 'Déjalas en blanco y Farol las leerá de la mesa.'),
        el('div', { class: 'dos' }, number('Pequeña', blinds[0], 'Automática', (v) => { blinds[0] = v; }), number('Grande', blinds[1], 'Automática', (v) => { blinds[1] = v; }))),
      el('label', { class: 'casilla' }, el('input', { type: 'checkbox', checked: voice, onchange: (e) => { voice = e.target.checked; } }), el('span', {}, 'Decirme la jugada en voz alta')),
      el('label', { class: 'casilla' }, el('input', { type: 'checkbox', checked: sound, onchange: (e) => { sound = e.target.checked; } }), el('span', {}, 'Avisarme con un sonido si no ve bien la mesa')),
      money(s),
      el('label', { class: 'casilla' }, el('input', { type: 'checkbox', checked: !!s.timing, onchange: (e) => { s.timing = e.target.checked; } }), el('span', {}, 'Medir tiempos (para saber qué va lento)')),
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
  el('p', {}, 'Con el programa instalado en tu ordenador, en esta sección le das a «Ya estoy sentado» y verás aquí la mesa, el análisis en directo y qué haría Farol. Juegas siempre tú.'),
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

function scene({ situation: { hand, view, people = [] }, analysis, busy, phase }) {
  const label = analysis?.action && !busy && DECIDED.includes(phase) ? analysis.label : '';
  // Fichas en ciegas grandes: en torneo es lo que decide cuánto margen tiene cada uno.
  const depth = (p) => (hand.bb > 0 && !p.folded ? `${Math.round((p.stack + p.bet) / hand.bb)} ciegas` : '');
  // Con 10 ciegas o menos el torneo es todo o nada: se avisa debajo de tus cartas.
  const mine = (p) => {
    const left = hand.bb > 0 && !p.folded ? Math.round((p.stack + p.bet) / hand.bb) : 0;
    return left > 0 && left <= 10 ? `${depth(p)}: todo o nada` : depth(p);
  };
  return {
    turn: view.over ? null : view.to_act,
    pot: view.pot,
    message: '',
    board: hand.board,
    seats: view.players.map((p, i) => ({
      name: p.name, stack: p.stack, bet: view.over ? 0 : p.bet, folded: p.folded, allIn: p.all_in, dealer: i === hand.button,
      cards: i === 0 ? hand.players[0].cards : null, won: 0,
      made: i === 0 ? [view.hand, mine(p)].filter(Boolean).join(' · ') : '',
      note: i === 0 ? label : rivalNote(people[i], depth(p)),
    })),
  };
}

/** «agresivo · 23 ciegas» o, mientras no hay manos suficientes, «5 manos vistas · 23 ciegas». */
function rivalNote(known, depth) {
  const style = known?.style || (known?.hands ? `${known.hands} ${known.hands === 1 ? 'mano vista' : 'manos vistas'}` : '');
  return [style, depth].filter(Boolean).join(' · ');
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

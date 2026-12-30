// Arranque y cambio de sección.

import { Advisor } from './advisor.js';
import { Brain } from './brain.js';
import { Live } from './live.js';
import { Practice } from './practice.js';
import { renderScores } from './scores.js';
import { Table } from './table.js';
import { $, el, money } from './util.js';

const VIEWS = ['directo', 'jugar', 'mano', 'marcador'];
/** En el ordenador se entra directamente a la partida de verdad; en la página publicada, a jugar. */
const FIRST = Live.local ? 'directo' : 'jugar';
const section = (name) => $(`[data-vista="${name}"]`);

const loading = $('.carga');
const brain = new Brain((bytes) => { loading.textContent = `Cargando la estrategia… ${money(Math.round(bytes / 1e5) / 10)} MB`; });

const practice = new Practice(section('jugar'), brain, new Table($('.mesa', section('jugar'))));
const advisor = new Advisor(section('mano'), brain, (root, handlers) => new Table(root, handlers));
const live = new Live(section('directo'), (root) => new Table(root));

// --- Marcador: contra la máquina y, si se ha usado, la partida de verdad ------------------------------

let board = 'maquina';

function scores() {
  const root = section('marcador');
  const real = Boolean(live.history.length || live.rivals.length);
  const sheet = el('div', { class: 'hojas' });
  const tabs = real && el('div', { class: 'modos', role: 'group', 'aria-label': 'Qué resultados ver' },
    [['maquina', 'Contra la máquina'], ['real', 'Partidas de verdad']].map(([key, text]) => el('button', {
      type: 'button', 'aria-pressed': String(board === key), onclick: () => { board = key; scores(); },
    }, text)));
  root.replaceChildren(...[tabs, sheet].filter(Boolean));
  renderScores(sheet, real && board === 'real' ? {
    title: 'Partidas de verdad',
    empty: 'Aquí verás cómo te va en tu app.',
    results: live.history,
    rivals: live.rivals,
    clearResults: () => live.forget('historial'),
    forgetRivals: () => live.forget('rivales'),
  } : {
    title: 'Mesa libre',
    empty: 'Juega alguna mano, o deja que juegue Farol, y aquí verás quién lo hace mejor.',
    results: practice.results,
    games: practice.finished,
    rivals: practice.rivals,
    clearResults: () => { practice.resetResults(); scores(); },
    forgetRivals: () => { practice.forgetRivals(); scores(); },
  });
}
live.onHistory = () => { if (current() === 'marcador') scores(); };

const current = () => (VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : FIRST);

function show() {
  const name = current();
  for (const v of VIEWS) section(v).hidden = v !== name;
  for (const a of document.querySelectorAll('.cabecera nav a')) {
    if (a.hash === `#${name}`) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  practice.setActive(name === 'jugar' && !document.hidden);
  advisor.setActive(name === 'mano');
  if (name === 'marcador') scores();
}

brain.ready.then(() => {
  loading.hidden = true;
  addEventListener('hashchange', show);
  document.addEventListener('visibilitychange', show);
  show();
}, (error) => {
  loading.textContent = `Farol no ha podido arrancar: ${error.message}. Actualiza el navegador o vuelve a cargar la página.`;
});

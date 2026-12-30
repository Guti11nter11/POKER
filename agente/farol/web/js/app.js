// Arranque y cambio de sección.

import { Advisor } from './advisor.js';
import { Brain } from './brain.js';
import { Pilot } from './pilot.js';
import { idle, Practice } from './practice.js';
import { renderScores } from './scores.js';
import { Table } from './table.js';
import { $, el, money } from './util.js';

const VIEWS = ['mesa', 'consejero', 'piloto', 'marcador'];
const section = (name) => $(`[data-vista="${name}"]`);

const loading = $('.carga');
const brain = new Brain((bytes) => { loading.textContent = `Cargando la estrategia… ${money(Math.round(bytes / 1e5) / 10)} MB`; });

const mesa = section('mesa');
$('.pensar', mesa).replaceChildren(...idle());
const practice = new Practice(mesa, brain, new Table($('.mesa', mesa)));
const advisor = new Advisor(section('consejero'), brain, (root, handlers) => new Table(root, handlers));

const pilot = new Pilot(section('piloto'), (root) => new Table(root));

// --- Marcador: la práctica y, si se ha usado el piloto, las partidas de verdad -----------------------

let board = 'practica';

function scores() {
  const root = section('marcador');
  const real = Boolean(pilot.history.length || pilot.rivals.length);
  const sheet = el('div', { class: 'hojas' });
  const tabs = real && el('div', { class: 'modos', role: 'group', 'aria-label': 'Qué resultados ver' },
    [['practica', 'Práctica'], ['real', 'Partidas de verdad']].map(([key, text]) => el('button', {
      type: 'button', 'aria-pressed': String(board === key), onclick: () => { board = key; scores(); },
    }, text)));
  root.replaceChildren(...[tabs, sheet].filter(Boolean));
  renderScores(sheet, real && board === 'real' ? {
    title: 'Partidas de verdad',
    empty: 'Aquí verás cómo va Farol en tu app.',
    results: pilot.history,
    rivals: pilot.rivals,
    clearResults: () => pilot.forget('historial'),
    forgetRivals: () => pilot.forget('rivales'),
  } : {
    title: 'Mesa de práctica',
    empty: 'Juega alguna mano en la mesa, o deja que juegue Farol, y aquí verás quién lo hace mejor.',
    results: practice.results,
    rivals: practice.rivals,
    clearResults: () => { practice.resetResults(); scores(); },
    forgetRivals: () => { practice.forgetRivals(); scores(); },
  });
}
pilot.onHistory = () => { if (current() === 'marcador') scores(); };

const current = () => (VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'mesa');

function show() {
  const name = current();
  for (const v of VIEWS) section(v).hidden = v !== name;
  for (const a of document.querySelectorAll('.cabecera nav a')) {
    if (a.hash === `#${name}`) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  practice.setActive(name === 'mesa' && !document.hidden);
  advisor.setActive(name === 'consejero');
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

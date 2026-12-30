// Arranque y cambio de sección.

import { Advisor } from './advisor.js';
import { Brain } from './brain.js';
import { idle, Practice } from './practice.js';
import { renderScores } from './scores.js';
import { Table } from './table.js';
import { $, money } from './util.js';

const VIEWS = ['mesa', 'consejero', 'piloto', 'marcador'];
const section = (name) => $(`[data-vista="${name}"]`);

const loading = $('.carga');
const brain = new Brain((bytes) => { loading.textContent = `Cargando la estrategia… ${money(Math.round(bytes / 1e5) / 10)} MB`; });

const mesa = section('mesa');
$('.pensar', mesa).replaceChildren(...idle());
const practice = new Practice(mesa, brain, new Table($('.mesa', mesa)));
const advisor = new Advisor(section('consejero'), brain, (root, handlers) => new Table(root, handlers));

const scores = () => renderScores(section('marcador'), {
  title: 'Mesa de práctica',
  empty: 'Juega alguna mano en la mesa, o deja que juegue Farol, y aquí verás quién lo hace mejor.',
  results: practice.results,
  rivals: practice.rivals,
  clearResults: () => { practice.resetResults(); scores(); },
  forgetRivals: () => { practice.forgetRivals(); scores(); },
});

function show() {
  const name = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'mesa';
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

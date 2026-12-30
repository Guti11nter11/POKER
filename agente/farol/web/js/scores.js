// Marcador: quién va ganando (tú o el Farol) y cómo juega cada rival.

import { el, money, percent, plural, signed, svg } from './util.js';

const SERIES = [
  { who: 1, name: 'Farol', color: 'var(--azul-dato)' },
  { who: 0, name: 'Tú', color: 'var(--rojo-dato)' },
];

/** `results` es una lista de `[ciegas ganadas, jugó Farol]`, una por mano. */
function split(results) {
  return SERIES.map((s) => {
    const own = results.filter((r) => r[1] === s.who).map((r) => r[0]);
    let sum = 0;
    const line = [0, ...own.map((x) => (sum += x))];
    const mean = own.length ? sum / own.length : 0;
    const spread = own.length > 1 ? Math.sqrt(own.reduce((t, x) => t + (x - mean) ** 2, 0) / (own.length - 1) / own.length) : Infinity;
    return { ...s, hands: own.length, total: sum, line, per100: mean * 100, margin: 196 * spread };
  }).filter((s) => s.hands);
}

/** Lectura honrada del resultado: con pocas manos manda la suerte. */
function reading(s) {
  if (s.hands < 30) return 'Muy pocas manos para sacar conclusiones.';
  const [lo, hi] = [s.per100 - s.margin, s.per100 + s.margin];
  if (lo > 0) return 'Gana más de lo que explica la suerte.';
  if (hi < 0) return 'Pierde más de lo que explica la mala suerte.';
  return 'Todavía puede ser cosa de la suerte.';
}

function niceStep(span) {
  const raw = span / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map((k) => k * mag).find((s) => s >= raw);
}

function chart(series) {
  const box = el('div', { class: 'grafica' });
  const root = svg('svg', { role: 'img', 'aria-label': series.map((s) => `${s.name}: ${signed(s.total)} ciegas en ${plural(s.hands, 'mano', 'manos')}`).join('. ') });
  const tip = el('div', { class: 'globo', hidden: true });
  box.append(root, tip);
  const height = 260;
  const pad = { top: 14, right: 84, bottom: 34, left: 48 };
  const longest = Math.max(...series.map((s) => s.hands));
  const all = series.flatMap((s) => s.line);
  let [lo, hi] = [Math.min(0, ...all), Math.max(0, ...all)];
  const step = niceStep(Math.max(hi - lo, 4));
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  let geometry = null;

  const draw = () => {
    const width = root.clientWidth;
    if (!width) return;
    root.setAttribute('viewBox', `0 0 ${width} ${height}`);
    const x = (i) => pad.left + (i / longest) * (width - pad.left - pad.right);
    const y = (v) => pad.top + ((hi - v) / (hi - lo)) * (height - pad.top - pad.bottom);
    geometry = { x, y, width };
    const parts = [];
    for (let v = lo; v <= hi + step / 2; v += step) {
      parts.push(svg('line', { x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v), class: Math.abs(v) < step / 2 ? 'base' : 'guia' }));
      const t = svg('text', { x: pad.left - 8, y: y(v) + 4, 'text-anchor': 'end' });
      t.textContent = signed(v).replace(',0', '');
      parts.push(t);
    }
    for (const [i, anchor] of [[0, 'start'], [longest, 'end']]) {
      const t = svg('text', { x: x(i), y: height - 10, 'text-anchor': anchor });
      t.textContent = i ? plural(i, 'mano', 'manos') : '0';
      parts.push(t);
    }
    // Las etiquetas del final se separan si las dos líneas acaban casi a la misma altura.
    const ends = series.map((s) => ({ s, y: y(s.total) })).sort((a, b) => a.y - b.y);
    if (ends.length === 2 && ends[1].y - ends[0].y < 18) {
      const middle = (ends[0].y + ends[1].y) / 2;
      ends[0].y = middle - 9;
      ends[1].y = middle + 9;
    }
    for (const s of series) {
      const every = Math.max(1, Math.floor(s.line.length / 600));
      const points = s.line.map((v, i) => [i, v]).filter(([i]) => i % every === 0 || i === s.line.length - 1);
      parts.push(svg('path', { d: `M${points.map(([i, v]) => `${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join('L')}`, class: 'linea', style: `stroke:${s.color}` }));
      parts.push(svg('circle', { cx: x(s.hands), cy: y(s.total), r: 5, class: 'punto', style: `fill:${s.color}` }));
      const label = svg('text', { x: x(s.hands) + 10, y: ends.find((e) => e.s === s).y + 5, class: 'final' });
      label.textContent = `${s.name} ${signed(s.total).replace(/,\d$/, '')}`;
      parts.push(label);
    }
    root.replaceChildren(...parts, svg('line', { class: 'mira', y1: pad.top, y2: height - pad.bottom, visibility: 'hidden' }));
  };
  const watcher = new ResizeObserver(draw);
  watcher.observe(root);

  const point = (clientX) => {
    if (!geometry) return;
    const left = root.getBoundingClientRect().left;
    const span = geometry.width - pad.left - pad.right;
    const i = Math.max(0, Math.min(longest, Math.round(((clientX - left - pad.left) / span) * longest)));
    const mark = root.querySelector('.mira');
    mark.setAttribute('x1', geometry.x(i));
    mark.setAttribute('x2', geometry.x(i));
    mark.setAttribute('visibility', 'visible');
    tip.hidden = false;
    tip.replaceChildren(el('b', {}, `Mano ${money(i)}`), ...series.filter((s) => i < s.line.length).map((s) => el('span', {}, el('i', { style: { background: s.color } }), `${s.name}: ${signed(s.line[i])}`)));
    tip.style.left = `${Math.min(geometry.x(i) + 12, geometry.width - 130)}px`;
  };
  const leave = () => { tip.hidden = true; root.querySelector('.mira')?.setAttribute('visibility', 'hidden'); };
  root.addEventListener('pointermove', (e) => point(e.clientX));
  root.addEventListener('pointerdown', (e) => point(e.clientX));
  root.addEventListener('pointerleave', leave);
  return box;
}

function figures(series) {
  return el('table', { class: 'cifras' },
    el('thead', {}, el('tr', {}, ['Quién jugaba', 'Manos', 'Resultado', 'Cada 100 manos'].map((t) => el('th', { scope: 'col' }, t)))),
    el('tbody', {}, series.map((s) => el('tr', {},
      el('th', { scope: 'row' }, el('i', { class: 'muestra', style: { background: s.color } }), s.name),
      el('td', {}, money(s.hands)),
      el('td', {}, signed(s.total)),
      el('td', {}, signed(s.per100), s.hands > 29 ? el('small', {}, ` ±${money(Math.round(s.margin))}`) : null)))));
}

const rate = (part, whole) => (whole ? percent(part / whole) : '–');

function rivalsTable(rivals) {
  const known = rivals.filter((r) => r.profile?.stats?.hands);
  if (!known.length) return el('p', {}, 'Cuando hayas jugado algunas manos, aquí verás cómo juega cada uno.');
  return el('table', { class: 'cifras' },
    el('thead', {}, el('tr', {}, ['Rival', 'Manos', 'Entra', 'Sube', 'Se retira'].map((t) => el('th', { scope: 'col' }, t)))),
    el('tbody', {}, known.map((r) => {
      const s = r.profile.stats;
      return el('tr', {}, el('th', { scope: 'row' }, r.name, el('small', {}, r.label ? r.label[0].toUpperCase() + r.label.slice(1) : 'Aún no hay manos suficientes')),
        el('td', {}, money(s.hands)), el('td', {}, rate(s.vpip, s.hands)), el('td', {}, rate(s.pfr, s.hands)), el('td', {}, rate(s.folded, s.faced)));
    })));
}

/** Botón que pide confirmación en el mismo sitio antes de borrar nada. */
export function askTwice(text, sure, action) {
  const button = el('button', { type: 'button', class: 'secundario' }, text);
  let armed = false;
  button.addEventListener('click', () => {
    if (armed) return action();
    armed = true;
    button.textContent = sure;
    setTimeout(() => { armed = false; button.textContent = text; }, 4000);
  });
  return button;
}

/** Dibuja una pestaña del marcador. `source` da los resultados, los rivales y cómo borrarlos. */
export function renderScores(root, source) {
  const series = split(source.results);
  const result = series.length
    ? [chart(series), figures(series), ...series.map((s) => el('p', { class: 'lectura' }, el('b', {}, `${s.name}: `), reading(s)))]
    : [el('p', {}, source.empty)];
  root.replaceChildren(
    el('div', { class: 'papel hoja' }, el('h2', {}, source.title), el('p', { class: 'comentario' }, 'En ciegas grandes: la forma de medir el resultado sin que importe cuánto valen las fichas.'), ...result),
    el('div', { class: 'papel hoja' }, el('h2', {}, 'Cómo juega cada uno'), rivalsTable(source.rivals),
      el('p', { class: 'comentario' }, '«Entra» dice en cuántas manos pone fichas por gusto antes del flop; «Sube», en cuántas lo hace subiendo; «Se retira», cuántas veces abandona si le apuestan después. Farol se adapta a cada uno.'),
      el('div', { class: 'pie' }, askTwice('Borrar resultados', 'Pulsa otra vez para borrarlos', source.clearResults), askTwice('Olvidar a los rivales', 'Pulsa otra vez para olvidarlos', source.forgetRivals))));
}

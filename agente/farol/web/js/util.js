// Utilidades pequeñas que comparte toda la interfaz.

export const $ = (selector, root = document) => root.querySelector(selector);

/** Crea un elemento: `el('p', { class: 'nota', onclick }, 'texto', otroElemento)`. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'style') for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
    else if (key in node && !key.startsWith('aria') && typeof value !== 'string') node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export function svg(tag, props = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(props)) {
    if (value !== undefined && value !== null) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter(Boolean));
  return node;
}

/** Icono definido en `index.html` como `<symbol id="...">`. */
export const icon = (name, cls = '') => {
  const use = svg('use');
  use.setAttribute('href', `#${name}`);
  return svg('svg', { class: `icono ${cls}`, 'aria-hidden': 'true', viewBox: '0 0 24 24' }, use);
};

const amounts = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2, useGrouping: 'always' });
const oneDecimal = new Intl.NumberFormat('es-ES', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Fichas o dinero: «1.250», «0,75». */
export const money = (x) => amounts.format(Math.round(x * 100) / 100);

/** Ciegas con signo: «+1,8», «−0,4». */
export const signed = (x) => {
  const rounded = Math.round(x * 10) / 10;
  if (Object.is(rounded, -0) || rounded === 0) return '0,0';
  return (rounded > 0 ? '+' : '−') + oneDecimal.format(Math.abs(rounded));
};

export const percent = (x) => `${Math.round(x * 100)} %`;

export const plural = (n, one, many) => `${money(n)} ${n === 1 ? one : many}`;

/** Lee un número escrito a la española o a la inglesa: «1.250,5», «0.75», «1 250». */
export function parseNumber(text) {
  let t = String(text).replace(/[^\d.,]/g, '');
  const comma = t.lastIndexOf(',');
  const dot = t.lastIndexOf('.');
  if (comma >= 0 && dot >= 0) {
    // El que aparece más a la derecha separa los decimales.
    t = comma > dot ? t.replaceAll('.', '').replace(',', '.') : t.replaceAll(',', '');
  } else if (comma >= 0 || dot >= 0) {
    const mark = comma >= 0 ? ',' : '.';
    const parts = t.split(mark);
    const thousands = parts.length > 2 || (parts[1].length === 3 && parts[0] !== '0' && parts[0] !== '');
    t = thousands ? parts.join('') : parts.join('.');
  }
  const x = Number.parseFloat(t);
  return Number.isFinite(x) ? x : null;
}

export const wait = (ms) => new Promise((done) => setTimeout(done, ms));

export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Semilla de 52 bits tomada del azar del sistema. */
export function randomSeed() {
  const [a, b] = crypto.getRandomValues(new Uint32Array(2));
  return (a & 0xfffff) * 2 ** 32 + b;
}

/** Guardado en el navegador. Si no está disponible, la página funciona igual pero sin memoria. */
export const store = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(`farol.${key}`);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(`farol.${key}`, JSON.stringify(value));
    } catch {
      // Sin espacio o sin permiso: no pasa nada.
    }
  },
};

/** Abre un cuadro de diálogo nativo con un título y contenido; se cierra con Escape o pulsando fuera. */
export function openDialog(title, content, { wide = false } = {}) {
  const close = el('button', { class: 'cerrar', type: 'button', 'aria-label': 'Cerrar' }, icon('i-cerrar'));
  const dialog = el('dialog', { class: `papel ventana${wide ? ' ancha' : ''}` },
    el('header', {}, el('h2', {}, title), close), content);
  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (e) => e.target === dialog && dialog.close());
  dialog.addEventListener('close', () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

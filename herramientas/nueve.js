// Mesa de 9 en un móvil pequeño, uno normal y una tableta: que nadie tape a nadie.
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const errors = [];
  await Promise.all([['n360', 360, 640], ['n390', 390, 844], ['n820', 820, 1100]].map(async ([n, w, h]) => {
    const ctx = await b.newContext({ viewport: { width: w, height: h } }); const p = await ctx.newPage();
    p.on('pageerror', (e) => errors.push(n + e.message));
    await p.addInitScript(() => localStorage.setItem('farol.mesa.ajustes', JSON.stringify({ players: 9, pace: 'normal' })));
    await p.goto('http://127.0.0.1:8123/#mesa');
    await p.waitForTimeout(5000);
    await p.screenshot({ path: `shots/${n}.png` });
    // Solapes entre asientos, cartas propias y bote.
    const over = await p.evaluate(() => {
      const boxes = [...document.querySelectorAll('[data-vista=mesa] .asiento, [data-vista=mesa] .heroe, [data-vista=mesa] .comunes, [data-vista=mesa] .bote')].map((e) => [e.className + ' ' + (e.getAttribute('aria-label') || ''), e.getBoundingClientRect()]).filter(([, r]) => r.width);
      const out = [];
      for (let i = 0; i < boxes.length; i++) for (let j = 0; j < i; j++) {
        const [a, b] = [boxes[i][1], boxes[j][1]];
        const x = Math.min(a.right, b.right) - Math.max(a.left, b.left), y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (x > 4 && y > 4) out.push([boxes[i][0], boxes[j][0], Math.round(x), Math.round(y)]);
      }
      return { out, alto: document.documentElement.scrollHeight, ventana: innerHeight };
    });
    console.log(n, JSON.stringify(over));
    await ctx.close();
  }));
  console.log(errors); await b.close();
})();

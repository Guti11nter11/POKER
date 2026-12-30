//! Entrenamiento por autojuego: MCCFR con muestreo externo, vectorizado sobre las manos propias.
//!
//! En cada iteración se reparte una mano al azar (de 2 a 9 jugadores, fichas al azar) y un
//! jugador recorre todas sus opciones mientras los demás juegan su estrategia actual. Lo que
//! habría ganado de más con cada acción ("arrepentimiento") corrige la estrategia. La media de
//! todas las iteraciones es la que tiende al equilibrio, y es la que se guarda.
//!
//! Los rivales no ven las cartas de quien recorre el árbol, así que un mismo recorrido vale para
//! todas sus manos posibles a la vez (entre 465 y 990): cuesta unas veinte veces más que con una
//! sola mano y aporta cientos de veces más información.
//!
//! Los hilos comparten tablas sin cerrojos: perder alguna suma suelta no afecta al resultado.

use farol_core::cards::{class169, combo_index, Card, COMBO_CLASS, N_COMBOS};
use farol_core::ctx::{context, options, Options, A_FOLD, N_ACT};
use farol_core::eval::Eval;
use farol_core::game::{State, MAXP};
use farol_core::hands::*;
use farol_core::plan::{cost_level, quantize, Plan, Table, K_PRE};
use farol_core::rng::Rng;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering::Relaxed};
use std::time::Instant;

pub const BB: i32 = 100;
/// Con esta probabilidad cada rival hace algo al azar: la estrategia aprende a castigar errores humanos
/// y conoce situaciones que dos jugadores perfectos nunca alcanzarían.
const TREMBLE: f32 = 0.04;
/// Celdas por fila: arrepentimientos, suma de estrategia, coste de cada acción en botes y peso de ese coste.
const W: usize = 3 * N_ACT + 1;
/// Marca que hace que ninguna clave de contexto sea 0 (0 = hueco libre).
const USED: u32 = 1 << 30;

pub struct Shared {
    rows: usize,
    mask: usize,
    keys: Box<[AtomicU32]>,
    visits: Box<[AtomicU32]>,
    cells: Box<[AtomicU32]>,
    used: AtomicU32,
}

fn zeroed(n: usize) -> Box<[AtomicU32]> {
    // `vec![0u32]` pide memoria ya a cero: solo ocupa RAM lo que de verdad se toca.
    let b = vec![0u32; n].into_boxed_slice();
    // SAFETY: AtomicU32 tiene el mismo tamaño, alineación y representación que u32.
    unsafe { Box::from_raw(Box::into_raw(b) as *mut [AtomicU32]) }
}

impl Shared {
    fn new(rows: usize, bits: u32) -> Shared {
        let cap = 1usize << bits;
        Shared {
            rows,
            mask: cap - 1,
            keys: zeroed(cap),
            visits: zeroed(cap),
            cells: zeroed(cap * rows * W),
            used: AtomicU32::new(0),
        }
    }

    #[inline]
    fn slot(&self, key: u32) -> usize {
        let key = key | USED;
        let mut i = (key as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15) as usize >> 40 & self.mask;
        loop {
            let k = self.keys[i].load(Relaxed);
            if k == key {
                return i;
            }
            if k == 0 {
                match self.keys[i].compare_exchange(0, key, Relaxed, Relaxed) {
                    Ok(_) => {
                        assert!((self.used.fetch_add(1, Relaxed) as usize) < self.mask * 9 / 10, "tabla llena");
                        return i;
                    }
                    Err(k) if k == key => return i,
                    _ => {}
                }
            }
            i = (i + 1) & self.mask;
        }
    }

    #[inline(always)]
    fn row(&self, slot: usize, row: usize) -> &[AtomicU32] {
        let at = (slot * self.rows + row) * W;
        &self.cells[at..at + W]
    }

    fn scale(&self, f: f32, threads: usize) {
        let n = self.mask + 1;
        std::thread::scope(|s| {
            for t in 0..threads {
                s.spawn(move || {
                    for i in (t..n).step_by(threads) {
                        if self.keys[i].load(Relaxed) != 0 {
                            for c in &self.cells[i * self.rows * W..(i + 1) * self.rows * W] {
                                c.store((f32::from_bits(c.load(Relaxed)) * f).to_bits(), Relaxed);
                            }
                        }
                    }
                });
            }
        });
    }

    /// Estrategia media cuantizada; descarta situaciones con muy pocas visitas.
    fn export(&self, min_visits: u32) -> Table {
        let mut slots: Vec<(u32, usize)> = (0..=self.mask)
            .filter(|&i| self.keys[i].load(Relaxed) != 0 && self.visits[i].load(Relaxed) >= min_visits)
            .map(|i| (self.keys[i].load(Relaxed) & !USED, i))
            .collect();
        slots.sort_unstable();
        let mut cells = Vec::with_capacity(slots.len() * self.rows * N_ACT);
        let mut costs = Vec::with_capacity(slots.len() * self.rows * N_ACT);
        for &(_, i) in &slots {
            let rows: Vec<Option<([u8; N_ACT], [u8; N_ACT])>> = (0..self.rows)
                .map(|r| {
                    let c = self.row(i, r);
                    let at = |k: usize| f32::from_bits(c[k].load(Relaxed));
                    let p: [f32; N_ACT] = std::array::from_fn(|a| at(N_ACT + a));
                    let inv = 1.0 / at(3 * N_ACT).max(1e-9);
                    let cost: [f32; N_ACT] = std::array::from_fn(|a| (at(2 * N_ACT + a) * inv).max(0.0));
                    // El coste se mide respecto a la mejor acción.
                    let best = (0..N_ACT).filter(|&a| p[a] > 0.0).map(|a| cost[a]).fold(f32::MAX, f32::min);
                    (p.iter().sum::<f32>() > 0.0).then(|| (quantize(&p), cost.map(|x| cost_level(x - best))))
                })
                .collect();
            for r in 0..self.rows {
                // Una mano que no llegó a jugarse aquí copia a la más cercana en fuerza.
                let near = (0..self.rows)
                    .flat_map(|d| [r.checked_sub(d), Some(r + d)])
                    .flatten()
                    .find_map(|k| rows.get(k).copied().flatten())
                    .unwrap_or_default();
                cells.extend(near.0);
                costs.extend(near.1);
            }
        }
        let visits = slots.iter().map(|s| self.visits[s.1].load(Relaxed).max(1).ilog2() as u8).collect();
        Table::new(self.rows, slots.iter().map(|s| s.0).collect(), visits, cells, costs)
    }
}

struct Board {
    cards: [Card; 5],
    dead: u64,
    flop: [u8; N_COMBOS],
    turn: [u8; N_COMBOS],
    river: [u8; N_COMBOS],
    rank: [u16; N_COMBOS],
}

impl Board {
    fn random(b: &Buckets, ev: &Eval, rng: &mut Rng) -> Board {
        let mut x = Board {
            cards: [0; 5],
            dead: 0,
            flop: [0; N_COMBOS],
            turn: [0; N_COMBOS],
            river: [0; N_COMBOS],
            rank: [0; N_COMBOS],
        };
        rng.deal(&mut x.dead, &mut x.cards);
        let c = x.cards;
        b.flop_buckets([c[0], c[1], c[2]], &mut x.flop);
        b.turn_buckets(ev, [c[0], c[1], c[2], c[3]], &mut x.turn);
        ev.rank_all(&c, &mut x.rank);
        let mut hs = [0u16; N_COMBOS];
        river_strength(&x.rank, &mut hs);
        river_buckets(&hs, &mut x.river);
        x
    }
}

/// Máximo de manos propias posibles: 45 cartas libres en un mano a mano con el tablero repartido.
const MAXH: usize = 990;

/// Memoria de trabajo de una decisión propia; se reutiliza para no reservar en cada nodo.
struct Frame {
    v: [f32; MAXH],
    reach: [f32; MAXH],
}

struct Walker<'a> {
    pre: &'a Shared,
    post: &'a Shared,
    rng: Rng,
    /// Rivales: fila en cada ronda y valor final de su mano.
    row: [[u8; MAXP]; 4],
    rank: [u16; MAXP],
    /// Manos posibles de quien recorre: fila en cada ronda y valor final.
    m: usize,
    my_row: [[u8; MAXH]; 4],
    my_rank: [u16; MAXH],
    me: u8,
    pool: Vec<Box<Frame>>,
    nodes: u64,
}

impl<'a> Walker<'a> {
    fn new(pre: &'a Shared, post: &'a Shared, seed: u64) -> Self {
        Walker {
            pre,
            post,
            rng: Rng::new(seed),
            row: [[0; MAXP]; 4],
            rank: [0; MAXP],
            m: 0,
            my_row: [[0; MAXH]; 4],
            my_rank: [0; MAXH],
            me: 0,
            pool: Vec::new(),
            nodes: 0,
        }
    }

    /// Reparte a los rivales y enumera las manos que le quedan a `me`.
    fn deal(&mut self, bd: &Board, n: usize, me: u8, rng: &mut Rng) {
        self.me = me;
        let mut dead = bd.dead;
        for p in (0..n).filter(|&p| p != me as usize) {
            let mut h = [0u8; 2];
            rng.deal(&mut dead, &mut h);
            let c = combo_index(h[0], h[1]);
            self.row[0][p] = class169(h[0], h[1]) as u8;
            self.row[1][p] = bd.flop[c];
            self.row[2][p] = bd.turn[c];
            self.row[3][p] = bd.river[c];
            self.rank[p] = bd.rank[c];
        }
        let mut m = 0;
        for hi in 1..52u8 {
            if dead >> hi & 1 == 1 {
                continue;
            }
            for lo in 0..hi {
                if dead >> lo & 1 == 1 {
                    continue;
                }
                let c = combo_index(lo, hi);
                self.my_row[0][m] = COMBO_CLASS[c];
                self.my_row[1][m] = bd.flop[c];
                self.my_row[2][m] = bd.turn[c];
                self.my_row[3][m] = bd.river[c];
                self.my_rank[m] = bd.rank[c];
                m += 1;
            }
        }
        self.m = m;
    }

    fn jitter(&mut self) -> f32 {
        let u = self.rng.f32();
        if u < 0.55 {
            1.0
        } else {
            let sd = if u < 0.85 { 0.3 } else { 0.8 };
            (self.rng.normal() * sd).exp().clamp(0.45, 4.0)
        }
    }

    /// Valor final (en ciegas grandes) para cada mano propia.
    fn terminal(&mut self, s: &State, out: &mut [f32; MAXH]) {
        let me = self.me as usize;
        let paid = s.paid[me];
        let m = self.m;
        if s.in_hand.count_ones() == 1 {
            out[..m].fill((s.pot() - paid) as f32 / BB as f32);
            return;
        }
        // El cobro solo depende de a cuántos rivales gana la mano: es constante entre umbrales.
        let mut t: [u16; MAXP] = [0; MAXP];
        let mut k = 0;
        for p in 0..s.n {
            if p != self.me && s.is_in(p) && !t[..k].contains(&self.rank[p as usize]) {
                t[k] = self.rank[p as usize];
                k += 1;
            }
        }
        t[..k].sort_unstable();
        // Valores duplicados y desplazados para poder colocar la mano propia entre medias.
        let mut rank = self.rank.map(|r| r * 2);
        let mut value = |r: u16| {
            rank[me] = r;
            (s.payouts(&rank)[me] - paid) as f32 / BB as f32
        };
        let below = value(0);
        out[..m].fill(below);
        for &x in &t[..k] {
            let (eq, gt) = (value(2 * x), value(2 * x + 1));
            for (o, &r) in out[..m].iter_mut().zip(&self.my_rank[..m]) {
                *o = if r > x {
                    gt
                } else if r == x {
                    eq
                } else {
                    *o
                };
            }
        }
    }

    fn walk(&mut self, s: &State, reach: &[f32; MAXH], out: &mut [f32; MAXH]) {
        if s.over {
            return self.terminal(s, out);
        }
        self.nodes += 1;
        let p = s.to_act;
        let mine = p == self.me;
        let o = options(s, if mine { 1.0 } else { self.jitter() });
        let table: &'a Shared = if s.street == 0 { self.pre } else { self.post };
        let slot = table.slot(context(s));
        if mine {
            return self.own(s, &o, table, slot, reach, out);
        }

        let cells = table.row(slot, self.row[s.street as usize][p as usize] as usize);
        let sigma = regret_match(cells, &o);
        let mut pick = usize::MAX;
        if self.rng.f32() < TREMBLE {
            let mut k = self.rng.below(o.mask.count_ones());
            for a in 0..N_ACT {
                if o.has(a) {
                    if k == 0 {
                        pick = a;
                        break;
                    }
                    k -= 1;
                }
            }
        } else {
            let mut u = self.rng.f32();
            for a in 0..N_ACT {
                if o.has(a) {
                    pick = a;
                    u -= sigma[a];
                    if u < 0.0 {
                        break;
                    }
                }
            }
        }
        let mut t = s.clone();
        t.apply(o.act(pick));
        self.walk(&t, reach, out)
    }

    /// Nodo de quien recorre: prueba todas las acciones con todas sus manos y corrige las tablas.
    fn own(&mut self, s: &State, o: &Options, table: &Shared, slot: usize, reach: &[f32; MAXH], out: &mut [f32; MAXH]) {
        table.visits[slot].fetch_add(1, Relaxed);
        let m = self.m;
        let st = s.street as usize;
        let mut sigma = [[0f32; N_ACT]; K_PRE];
        let rows = table.rows;
        for (r, x) in sigma.iter_mut().enumerate().take(rows) {
            *x = regret_match(table.row(slot, r), o);
        }
        let tremble = TREMBLE / o.mask.count_ones() as f32;
        let mut f = self.pool.pop().unwrap_or_else(|| Box::new(Frame { v: [0.0; MAXH], reach: [0.0; MAXH] }));
        out[..m].fill(0.0);
        let my_row = self.my_row[st];
        // Por fila: manos vistas, con qué frecuencia se llega aquí y suma del valor de cada acción.
        let mut count = [0f32; K_PRE];
        let mut arrive = [0f32; K_PRE];
        for (&row, &r) in my_row[..m].iter().zip(&reach[..m]) {
            count[row as usize] += 1.0;
            arrive[row as usize] += r;
        }
        let mut total = [[0f32; K_PRE]; N_ACT];
        for a in 0..N_ACT {
            if !o.has(a) {
                continue;
            }
            let col: [f32; K_PRE] = std::array::from_fn(|r| sigma[r][a]);
            if a == A_FOLD {
                let v = -s.paid[self.me as usize] as f32 / BB as f32;
                for (e, &row) in out[..m].iter_mut().zip(&my_row[..m]) {
                    *e += col[row as usize] * v;
                }
                total[a] = count.map(|c| c * v);
                continue;
            }
            let Frame { v, reach: child } = &mut *f;
            let play = col.map(|x| (1.0 - TREMBLE) * x + tremble);
            for ((c, &r), &row) in child[..m].iter_mut().zip(&reach[..m]).zip(&my_row[..m]) {
                *c = r * play[row as usize];
            }
            let mut t = s.clone();
            t.apply(o.act(a));
            self.walk(&t, child, v);
            let sum = &mut total[a];
            for ((e, &x), &row) in out[..m].iter_mut().zip(&v[..m]).zip(&my_row[..m]) {
                *e += col[row as usize] * x;
                sum[row as usize] += x;
            }
        }

        let w = 1.0 / m as f32;
        let per_pot = w * BB as f32 / s.pot() as f32;
        for r in 0..rows {
            if count[r] == 0.0 {
                continue;
            }
            let mean: f32 = (0..N_ACT).map(|a| sigma[r][a] * total[a][r]).sum();
            let cells = table.row(slot, r);
            let add = |k: usize, x: f32| cells[k].store((f32::from_bits(cells[k].load(Relaxed)) + x).to_bits(), Relaxed);
            for a in 0..N_ACT {
                if o.has(a) {
                    let gain = total[a][r] - mean;
                    add(a, gain * w);
                    add(2 * N_ACT + a, -gain * per_pot);
                    if sigma[r][a] > 0.0 {
                        add(N_ACT + a, arrive[r] * sigma[r][a] * w);
                    }
                }
            }
            add(3 * N_ACT, count[r] * w);
        }
        self.pool.push(f);
    }
}

/// Estrategia actual: proporcional a los arrepentimientos positivos.
#[inline]
fn regret_match(cells: &[AtomicU32], o: &Options) -> [f32; N_ACT] {
    let mut sigma = [0f32; N_ACT];
    let mut sum = 0.0;
    for a in 0..N_ACT {
        if o.has(a) {
            sigma[a] = f32::from_bits(cells[a].load(Relaxed)).max(0.0);
            sum += sigma[a];
        }
    }
    if sum > 0.0 {
        let inv = 1.0 / sum;
        sigma.iter_mut().for_each(|x| *x *= inv);
    } else {
        let u = 1.0 / o.mask.count_ones() as f32;
        for a in 0..N_ACT {
            sigma[a] = if o.has(a) { u } else { 0.0 };
        }
    }
    sigma
}

/// Mesa al azar: jugadores, fichas, antes y botón, con más peso en lo que se ve en partidas entre amigos.
fn random_table(rng: &mut Rng) -> State {
    const WEIGHTS: [u32; 8] = [18, 14, 13, 13, 16, 9, 9, 8];
    let mut u = rng.below(100);
    let mut n = 2;
    for (i, &w) in WEIGHTS.iter().enumerate() {
        if u < w {
            n = i + 2;
            break;
        }
        u -= w;
    }
    let (lo, hi) = if rng.f32() < 0.6 { (15f32, 260f32) } else { (3.0, 60.0) };
    let base = lo * (hi / lo).powf(rng.f32());
    let equal = rng.f32() < 0.45;
    let mut stacks = [0i32; MAXP];
    for x in stacks.iter_mut().take(n) {
        let k = if equal { 1.0 } else { (rng.normal() * 0.6).exp() };
        *x = ((base * k).clamp(1.5, 400.0) * BB as f32) as i32;
    }
    let (ante, bb_ante) = match rng.below(10) {
        0 => (10 + rng.below(11) as i32, 0),
        1 => (0, BB),
        _ => (0, 0),
    };
    State::new(&stacks[..n], rng.below(n as u32) as u8, BB / 2, BB, ante, bb_ante)
}

pub struct Config {
    pub threads: usize,
    pub minutes: f64,
    pub epochs: usize,
    pub seed: u64,
}

pub fn train(b: Buckets, cfg: &Config, mut checkpoint: impl FnMut(&Plan, usize)) -> Plan {
    let ev = Eval::get();
    let pre = Shared::new(K_PRE, 16);
    let post = Shared::new(K_POST, 16);
    let start = Instant::now();
    let total = AtomicU64::new(0);
    let nodes = AtomicU64::new(0);
    let mut b = b;
    for epoch in 1..=cfg.epochs {
        let deadline = cfg.minutes * 60.0 * epoch as f64 / cfg.epochs as f64;
        std::thread::scope(|sc| {
            for t in 0..cfg.threads {
                let (pre, post, b, total, nodes) = (&pre, &post, &b, &total, &nodes);
                let job = move || {
                    let mut rng = Rng::new(cfg.seed ^ (epoch as u64) << 20 ^ (t as u64) << 8);
                    let mut pool: Vec<Board> = (0..32).map(|_| Board::random(b, ev, &mut rng)).collect();
                    let mut w = Walker::new(pre, post, rng.next_u64());
                    let ones = [1f32; MAXH];
                    let mut out = [0f32; MAXH];
                    let mut n = 0u64;
                    while start.elapsed().as_secs_f64() < deadline {
                        // Cada tablero se aprovecha para varias manos; se van renovando de uno en uno.
                        let k = rng.below(pool.len() as u32) as usize;
                        pool[k] = Board::random(b, ev, &mut rng);
                        for _ in 0..12 {
                            let bd = &pool[rng.below(pool.len() as u32) as usize];
                            let s = random_table(&mut rng);
                            if s.over {
                                continue;
                            }
                            w.deal(bd, s.n as usize, rng.below(s.n as u32) as u8, &mut rng);
                            w.walk(&s, &ones, &mut out);
                            n += 1;
                        }
                    }
                    total.fetch_add(n, Relaxed);
                    nodes.fetch_add(w.nodes, Relaxed);
                };
                std::thread::Builder::new().stack_size(64 << 20).spawn_scoped(sc, job).expect("no se pudo crear el hilo");
            }
        });
        let f = epoch as f32 / (epoch + 1) as f32;
        pre.scale(f, cfg.threads);
        post.scale(f, cfg.threads);
        let secs = start.elapsed().as_secs_f64();
        eprintln!(
            "época {epoch}/{}: {:.1} M recorridos, {:.1} mil/s, {:.2} M decisiones/s, {} situaciones preflop y {} postflop",
            cfg.epochs,
            total.load(Relaxed) as f64 / 1e6,
            total.load(Relaxed) as f64 / secs / 1e3,
            nodes.load(Relaxed) as f64 / secs / 1e6,
            pre.used.load(Relaxed),
            post.used.load(Relaxed),
        );
        if epoch % (cfg.epochs / 10).max(1) == 0 || epoch == cfg.epochs {
            let min = (4 * epoch as u32).min(300);
            let plan = Plan { buckets: b, pre: pre.export(min), post: post.export(min) };
            checkpoint(&plan, epoch);
            if epoch == cfg.epochs {
                return plan;
            }
            b = plan.buckets;
        }
    }
    unreachable!("la última época siempre devuelve el plan")
}

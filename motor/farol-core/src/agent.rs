//! La decisión en tiempo real.
//!
//! 1. Se repasa la mano acción por acción y se deduce qué cartas puede llevar cada rival
//!    (un peso para cada una de las 1326 combinaciones).
//! 2. Se simulan miles de finales con cada opción: cartas rivales sacadas de esos rangos,
//!    cartas comunes al azar y rivales que responden según su perfil.
//! 3. Se elige la opción que más fichas gana de media, con el plan entrenado como consejero
//!    cuando la diferencia es pequeña.

use crate::cards::{Card, COMBOS, COMBO_CLASS, COMBO_MASK, N_COMBOS};
use crate::ctx::{context, options, Options, A_ALLIN, A_CALL, A_FOLD, A_SMALL, N_ACT};
use crate::eval::Eval;
use crate::game::{bit, Act, State, MAXP, PREFLOP};
use crate::hands::{river_buckets, river_strength, Histogram, DEAD};
use crate::model::{kind, respond, row_rank, spot, Oversize, Profile, KINDS, SPOTS};
use crate::plan::{Plan, Probs};
use crate::prize::{Curve, Prizes};
use crate::rng::Rng;
use crate::style::{Style, Traits};
use std::cell::RefCell;
use std::rc::Rc;

/// Una mano vista desde fuera: todo lo público más las cartas del héroe.
#[derive(Clone, Debug)]
pub struct Hand {
    pub stacks: Vec<i32>,
    pub button: u8,
    pub sb: i32,
    pub bb: i32,
    pub ante: i32,
    pub bb_ante: i32,
    pub hero: u8,
    pub hole: Option<[Card; 2]>,
    pub board: Vec<Card>,
    pub actions: Vec<Act>,
}

impl Hand {
    pub fn initial_state(&self) -> State {
        State::new(&self.stacks, self.button, self.sb, self.bb, self.ante, self.bb_ante)
    }
}

pub type Range = [f32; N_COMBOS];

/// Cuántas cartas comunes hay en cada ronda.
pub const fn board_len(street: u8) -> usize {
    match street {
        0 => 0,
        s => s as usize + 2,
    }
}

/// Repasa la mano y mantiene el rango de cada jugador.
pub struct Tracker<'a> {
    plan: &'a Plan,
    pub state: State,
    pub ranges: Vec<Range>,
    pub hero: u8,
    pub hole: Option<[Card; 2]>,
    board: Vec<Card>,
    /// Grupo de cada combinación en la ronda actual (la clase 169 en preflop).
    rows: [u8; N_COMBOS],
    street_ready: u8,
    factors: Vec<[[f32; KINDS]; SPOTS]>,
}

/// Lo que se aprende al ver actuar a un jugador.
pub struct Seen {
    pub player: u8,
    pub spot: usize,
    pub kind: usize,
    /// Probabilidad que el modelo daba a cada tipo de acción.
    pub expected: [f32; KINDS],
}

impl<'a> Tracker<'a> {
    pub fn new(plan: &'a Plan, h: &Hand, profiles: &[Profile]) -> Tracker<'a> {
        let state = h.initial_state();
        let n = state.n as usize;
        let mut full = [1.0; N_COMBOS];
        let mine = h.hole.map_or(0, |c| 1u64 << c[0] | 1 << c[1]);
        for (w, m) in full.iter_mut().zip(COMBO_MASK.iter()) {
            if m & mine != 0 {
                *w = 0.0;
            }
        }
        let mut ranges = vec![full; n];
        // Los rivales no ven nuestras cartas: para ellos podemos tener cualquiera.
        ranges[h.hero as usize] = [1.0; N_COMBOS];
        let default = Profile::default();
        let factors = (0..n)
            .map(|p| {
                if p == h.hero as usize {
                    Profile::neutral().factors()
                } else {
                    profiles.get(p).unwrap_or(&default).factors()
                }
            })
            .collect();
        Tracker {
            plan,
            state,
            ranges,
            hero: h.hero,
            hole: h.hole,
            board: h.board.clone(),
            rows: COMBO_CLASS,
            street_ready: PREFLOP,
            factors,
        }
    }

    /// Avanza por todas las acciones conocidas. Devuelve lo observado de cada jugador.
    pub fn replay(&mut self, actions: &[Act]) -> Result<Vec<Seen>, String> {
        let mut seen = Vec::new();
        for (i, &a) in actions.iter().enumerate() {
            if self.state.over {
                return Err(format!("sobran acciones: la mano terminó en la número {i}"));
            }
            self.enter_street()?;
            seen.push(self.observe(a));
            self.state.try_apply(a).map_err(|e| format!("acción {} no válida: {e}", i + 1))?;
        }
        if !self.state.over {
            self.enter_street()?;
        }
        Ok(seen)
    }

    /// Al cambiar de ronda, descarta las manos que chocan con las cartas nuevas y las reagrupa.
    fn enter_street(&mut self) -> Result<(), String> {
        let st = self.state.street;
        if st == self.street_ready {
            return Ok(());
        }
        let k = board_len(st);
        if self.board.len() < k {
            return Err(format!("faltan cartas comunes: hay {} y hacen falta {k}", self.board.len()));
        }
        self.street_ready = st;
        let b = &self.board[..k];
        let dead = crate::cards::cards_mask(b);
        for r in self.ranges.iter_mut() {
            for (w, m) in r.iter_mut().zip(COMBO_MASK.iter()) {
                if m & dead != 0 {
                    *w = 0.0;
                }
            }
        }
        self.rows = street_rows(self.plan, b);
        Ok(())
    }

    /// Actualiza el rango de quien actúa según lo probable que era esa acción con cada mano.
    fn observe(&mut self, act: Act) -> Seen {
        let s = &self.state;
        let p = s.to_act as usize;
        let o = options(s, 1.0);
        let key = context(s);
        let slot = self.plan.table(key).slot(key);
        let sp = spot(s);
        let f = &self.factors[p][sp];
        let weights = action_weights(s, &o, act);
        let facing = Oversize::facing(s);
        let raising = match act {
            Act::RaiseTo(to) => Oversize::raising(s, to),
            _ => None,
        };
        let n_rows = if s.street == PREFLOP { 169 } else { crate::hands::K_POST };
        let mut like = [0f32; 169];
        let mut kinds = [[0f32; KINDS]; 169];
        for r in 0..n_rows {
            let mut pr = respond(self.plan, key, slot, r, o.mask, f);
            if let Some(big) = &facing {
                big.correct(&mut pr, o.mask, row_rank(s.street, r), f);
            }
            for a in 0..N_ACT {
                like[r] += pr[a] * weights[a];
                kinds[r][kind(a)] += pr[a];
            }
            if let Some(big) = &raising {
                like[r] *= big.fits(row_rank(s.street, r));
            }
        }
        let range = &mut self.ranges[p];
        let (mut total, mut mean) = (0.0, 0.0);
        let mut expected = [0.0; KINDS];
        for (w, &r) in range.iter().zip(self.rows.iter()) {
            if *w > 0.0 && r != DEAD {
                total += w;
                mean += w * like[r as usize];
                for k in 0..KINDS {
                    expected[k] += w * kinds[r as usize][k];
                }
            }
        }
        let inv = 1.0 / total.max(1e-20);
        mean *= inv;
        expected.iter_mut().for_each(|x| *x *= inv);
        if act != Act::Fold && mean > 0.0 {
            // Un fondo del 5 % evita descartar del todo manos que el modelo cree imposibles.
            let floor = 0.05 * mean;
            let norm = 1.0 / (mean * 1.05);
            for (w, &r) in range.iter_mut().zip(self.rows.iter()) {
                if r != DEAD {
                    *w *= (like[r as usize] + floor) * norm;
                }
            }
        }
        let seen = match act {
            Act::Fold => 0,
            Act::Check | Act::Call => 1,
            Act::RaiseTo(_) => 2,
        };
        Seen { player: p as u8, spot: sp, kind: seen, expected }
    }

    /// Tabla de grupos de la ronda actual.
    pub fn rows(&self) -> &[u8; N_COMBOS] {
        &self.rows
    }

    pub fn current_board(&self) -> &[Card] {
        &self.board[..board_len(self.state.street).min(self.board.len())]
    }

    /// Lo que haría el plan entrenado con la mano del héroe, sin mirar a los rivales concretos.
    pub fn book(&self, o: &Options) -> Option<Probs> {
        let h = self.hole?;
        let row = self.rows[crate::cards::combo_index(h[0], h[1])];
        Some(self.plan.probs(context(&self.state), row as usize, o.mask))
    }
}

/// Grupo de cada combinación para un tablero de 0, 3, 4 o 5 cartas.
pub fn street_rows(plan: &Plan, board: &[Card]) -> [u8; N_COMBOS] {
    let ev = Eval::get();
    let mut rows = [DEAD; N_COMBOS];
    match *board {
        [] => rows = COMBO_CLASS,
        [a, b, c] => plan.buckets.flop_buckets([a, b, c], &mut rows),
        [a, b, c, d] => plan.buckets.turn_buckets(ev, [a, b, c, d], &mut rows),
        [a, b, c, d, e] => {
            let (mut ranks, mut hs) = ([0; N_COMBOS], [0; N_COMBOS]);
            ev.rank_all(&[a, b, c, d, e], &mut ranks);
            river_strength(&ranks, &mut hs);
            river_buckets(&hs, &mut rows);
        }
        _ => panic!("tablero de {} cartas", board.len()),
    }
    for (r, m) in rows.iter_mut().zip(COMBO_MASK.iter()) {
        if board.iter().any(|&c| m >> c & 1 == 1) {
            *r = DEAD;
        }
    }
    rows
}

/// Grupo de una sola mano, sin calcular la tabla completa cuando no hace falta.
pub fn street_rows_for(plan: &Plan, board: &[Card], hole: [Card; 2]) -> usize {
    let c = crate::cards::combo_index(hole[0], hole[1]);
    if board.is_empty() {
        COMBO_CLASS[c] as usize
    } else {
        street_rows(plan, board)[c] as usize
    }
}

/// Reparte una acción real entre las abstractas. Una subida cuenta sobre todo para el tamaño
/// más parecido y un poco para los demás: el tamaño dice algo, pero menos que el hecho de subir.
fn action_weights(s: &State, o: &Options, act: Act) -> [f32; N_ACT] {
    let mut w = [0.0; N_ACT];
    match act {
        Act::Fold => w[A_FOLD] = 1.0,
        Act::Check | Act::Call => w[A_CALL] = 1.0,
        Act::RaiseTo(x) => {
            let base = (s.pot() + o.to_call) as f32;
            let size = |to: i32| ((to - s.cur_bet).max(1) as f32 / base).ln();
            let mut best = 0.0f32;
            for a in A_SMALL..N_ACT {
                if o.has(a) {
                    let d = (size(x) - size(o.to[a])) / 0.45;
                    w[a] = (-0.5 * d * d).exp().max(1e-6);
                    best = best.max(w[a]);
                }
            }
            if best > 0.0 {
                w.iter_mut().for_each(|x| {
                    if *x > 0.0 {
                        *x = 0.15 + 0.85 * *x / best;
                    }
                });
            } else {
                // El plan no contempla subir aquí: se trata como una jugada fuerte cualquiera.
                w[A_CALL] = 1.0;
            }
        }
    }
    w
}

/// Muestreo en tiempo constante de una distribución discreta (método del alias).
pub struct Alias {
    prob: Vec<f32>,
    other: Vec<u16>,
    item: Vec<u16>,
}

impl Alias {
    pub fn new(w: &Range) -> Option<Alias> {
        let item: Vec<u16> = (0..N_COMBOS as u16).filter(|&i| w[i as usize] > 0.0).collect();
        let total: f64 = item.iter().map(|&i| w[i as usize] as f64).sum();
        if item.is_empty() || total <= 0.0 {
            return None;
        }
        let n = item.len();
        let mut p: Vec<f64> = item.iter().map(|&i| w[i as usize] as f64 * n as f64 / total).collect();
        let mut other: Vec<u16> = (0..n as u16).collect();
        let (mut small, mut large): (Vec<usize>, Vec<usize>) = (0..n).partition(|&i| p[i] < 1.0);
        while let (Some(s), Some(&l)) = (small.pop(), large.last()) {
            other[s] = l as u16;
            p[l] -= 1.0 - p[s];
            if p[l] < 1.0 {
                large.pop();
                small.push(l);
            }
        }
        for i in small.into_iter().chain(large) {
            p[i] = 1.0;
        }
        Some(Alias { prob: p.iter().map(|&x| x as f32).collect(), other, item })
    }

    #[inline(always)]
    pub fn sample(&self, rng: &mut Rng) -> usize {
        let i = rng.below(self.item.len() as u32) as usize;
        let k = if rng.f32() < self.prob[i] { i } else { self.other[i] as usize };
        self.item[k] as usize
    }
}

struct RiverTab {
    rows: [u8; N_COMBOS],
    rank: [u16; N_COMBOS],
}

/// Rivers distintos con los que se prueba cada turn cuando se decide antes del flop.
const RIVERS: usize = 4;

/// Finales posibles del tablero, con las tablas de fuerza ya calculadas.
#[derive(Default)]
struct Runouts {
    flops: Vec<[u8; N_COMBOS]>,
    turns: Vec<[u8; N_COMBOS]>,
    rivers: Vec<RiverTab>,
    /// (flop, turn, river, cartas que añade)
    ends: Vec<(u16, u16, u16, u64)>,
}

fn river_tab(ev: &Eval, b: [Card; 5], hs: &mut [u16; N_COMBOS]) -> RiverTab {
    let mut t = RiverTab { rows: [0; N_COMBOS], rank: [0; N_COMBOS] };
    ev.rank_all(&b, &mut t.rank);
    river_strength(&t.rank, hs);
    river_buckets(hs, &mut t.rows);
    t
}

impl Runouts {
    /// Todos los finales de un tablero con al menos el flop.
    fn build(plan: &Plan, board: &[Card]) -> Runouts {
        let ev = Eval::get();
        let mut out = Runouts::default();
        let mut hs = [0u16; N_COMBOS];
        let live: Vec<Card> = (0..52).filter(|c| !board.contains(c)).collect();
        match *board {
            [a, b, c, d, e] => {
                out.rivers.push(river_tab(ev, [a, b, c, d, e], &mut hs));
                out.ends.push((0, 0, 0, 0));
            }
            [a, b, c, d] => {
                for (i, &r) in live.iter().enumerate() {
                    out.rivers.push(river_tab(ev, [a, b, c, d, r], &mut hs));
                    out.ends.push((0, 0, i as u16, 1 << r));
                }
            }
            [a, b, c] => {
                let mut hist: Vec<Histogram> = live.iter().map(|_| Histogram::default()).collect();
                for j in 1..live.len() {
                    for i in 0..j {
                        let k = out.rivers.len() as u16;
                        out.rivers.push(river_tab(ev, [a, b, c, live[i], live[j]], &mut hs));
                        hist[i].add(&hs);
                        hist[j].add(&hs);
                        let m = 1 << live[i] | 1 << live[j];
                        out.ends.push((0, i as u16, k, m));
                        out.ends.push((0, j as u16, k, m));
                    }
                }
                for h in &hist {
                    let mut t = [DEAD; N_COMBOS];
                    plan.buckets.assign_turn(h, &mut t);
                    out.turns.push(t);
                }
            }
            _ => unreachable!("sin flop se usa una muestra de tableros"),
        }
        out
    }

    /// Añade un flop y un turn al azar con varios rivers, o sustituye a los que ocupan el lugar `at`.
    /// Lo caro es analizar el turn: con varios rivers cada uno se aprovecha mejor.
    fn put_random(&mut self, plan: &Plan, at: usize, rng: &mut Rng) {
        let ev = Eval::get();
        let mut mask = 0;
        let mut b = [0u8; 4];
        rng.deal(&mut mask, &mut b);
        let (mut f, mut t) = ([DEAD; N_COMBOS], [DEAD; N_COMBOS]);
        plan.buckets.flop_buckets([b[0], b[1], b[2]], &mut f);
        plan.buckets.turn_buckets(ev, b, &mut t);
        let mut rivers = [0u8; RIVERS];
        rng.deal(&mut mask.clone(), &mut rivers);
        if at < self.flops.len() {
            self.flops[at] = f;
            self.turns[at] = t;
        } else {
            self.flops.push(f);
            self.turns.push(t);
        }
        let at = at.min(self.flops.len() - 1);
        for (i, r) in rivers.into_iter().enumerate() {
            let tab = river_tab(ev, [b[0], b[1], b[2], b[3], r], &mut [0; N_COMBOS]);
            let k = at * RIVERS + i;
            let end = (at as u16, at as u16, k as u16, mask | 1 << r);
            if k < self.ends.len() {
                self.rivers[k] = tab;
                self.ends[k] = end;
            } else {
                self.rivers.push(tab);
                self.ends.push(end);
            }
        }
    }

    /// Finales para decidir ahora. Calcularlos es lo más caro de una decisión, así que se guardan:
    /// en el mismo flop se decide varias veces, y antes del flop vale una reserva de tableros
    /// al azar que se renueva poco a poco.
    fn cached(plan: &Plan, board: &[Card], boards: usize, rng: &mut Rng) -> Rc<Runouts> {
        type Entry = Option<(usize, Vec<Card>, Rc<Runouts>)>;
        thread_local! {
            static LAST: RefCell<Entry> = const { RefCell::new(None) };
            static POOL: RefCell<Entry> = const { RefCell::new(None) };
        }
        let id = plan as *const Plan as usize;
        if board.is_empty() {
            return POOL.with_borrow_mut(|e| {
                if !matches!(e, Some((i, ..)) if *i == id) {
                    *e = Some((id, vec![], Rc::default()));
                }
                let rc = &mut e.as_mut().unwrap().2;
                let pool = Rc::get_mut(rc).expect("la reserva solo se usa durante una decisión");
                while pool.flops.len() < boards {
                    pool.put_random(plan, usize::MAX, rng);
                }
                for _ in 0..(boards / 12).max(1) {
                    let at = rng.below(pool.flops.len() as u32) as usize;
                    pool.put_random(plan, at, rng);
                }
                rc.clone()
            });
        }
        LAST.with_borrow_mut(|e| match e {
            Some((i, b, r)) if *i == id && b == board => r.clone(),
            _ => {
                let r = Rc::new(Runouts::build(plan, board));
                *e = Some((id, board.to_vec(), r.clone()));
                r
            }
        })
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Settings {
    /// Simulaciones por opción, como máximo.
    pub samples: u32,
    /// Flops con su turn entre los que se sortea cuando se decide antes del flop.
    pub boards: usize,
    /// Peso del plan entrenado al desempatar, en botes por unidad logarítmica.
    pub book_weight: f32,
    /// Ficha más pequeña con la que se apuesta.
    pub step: i32,
    pub seed: u64,
    /// Seguir simulando también las opciones ya descartadas, para dar cifras finas de todas.
    pub thorough: bool,
    /// Manera de jugar elegida; de serie, la que más gana.
    pub style: Style,
    /// En torneo, cuántos quedan y cuántos cobran: las fichas se cuentan en premio.
    pub prizes: Option<Prizes>,
}

impl Default for Settings {
    fn default() -> Self {
        Settings { samples: 12_000, boards: 160, book_weight: 0.02, step: 1, seed: 1, thorough: false, style: Style::default(), prizes: None }
    }
}

#[derive(Clone, Debug)]
pub struct Choice {
    pub act: Act,
    /// Fichas que gana de media respecto a retirarse ahora.
    pub ev: f32,
    /// Error estándar de esa media.
    pub se: f32,
    /// Cuánto baila el resultado de una vez a otra (desviación típica), en fichas.
    pub swing: f32,
    /// Probabilidad que le daba el plan entrenado.
    pub book: f32,
    pub samples: u32,
}

#[derive(Clone, Debug)]
pub struct Decision {
    pub best: usize,
    /// Lo que se haría jugando de manera estándar.
    pub standard: usize,
    pub choices: Vec<Choice>,
    /// Probabilidad de ganar si se llega a enseñar cartas contra los rangos actuales (reparte empates).
    pub equity: f32,
    pub to_call: i32,
    pub pot: i32,
}

/// Una de las manos simuladas, para poder enseñarla.
#[derive(Clone, Debug, PartialEq)]
pub struct Example {
    /// Cartas que se han dado a cada rival.
    pub cards: Vec<(u8, [Card; 2])>,
    /// Cartas comunes que faltaban por salir.
    pub board: Vec<Card>,
    /// Entre cuántos se reparte el bote si gana el héroe; 0 si pierde.
    pub shared_by: u8,
}

/// Recuento de las simulaciones de una misma situación. Se puede retomar para seguir pensando.
#[derive(Clone, Default)]
pub struct Tally {
    alive: Vec<bool>,
    sum: Vec<f64>,
    /// Suma de cuadrados, para saber cuánto riesgo tiene cada opción.
    squares: Vec<f64>,
    count: Vec<u32>,
    /// Medias por tanda, para estimar el error de las diferencias entre opciones.
    batches: Vec<Vec<f32>>,
    wins: f64,
    /// Manos simuladas hasta ahora.
    pub deals: u32,
    pub example: Option<Example>,
}

impl Tally {
    pub fn equity(&self) -> f32 {
        (self.wins / self.deals.max(1) as f64) as f32
    }

    /// Ya solo queda una opción: seguir simulando no cambiaría la jugada.
    pub fn settled(&self) -> bool {
        self.alive.iter().filter(|&&a| a).count() == 1
    }
}

/// Un reparto simulado: grupo de cada jugador en cada ronda, fuerza final y cartas.
struct Deal {
    rows: [[u8; MAXP]; 4],
    rank: [u16; MAXP],
    combo: [u16; MAXP],
    /// Cartas comunes añadidas.
    added: u64,
}

struct Playout<'a> {
    plan: &'a Plan,
    hero: u8,
    factors: &'a [[[f32; KINDS]; SPOTS]],
}

impl Playout<'_> {
    /// Juega la mano hasta el final desde `s`. Devuelve lo que cobra el héroe menos lo que pone desde ahora.
    fn run(&self, mut s: State, rows: &[[u8; MAXP]; 4], rank: &[u16; MAXP], paid_now: i32, rng: &mut Rng) -> f32 {
        let me = self.hero as usize;
        while !s.over {
            if !s.is_in(self.hero) {
                return (paid_now - s.paid[me]) as f32;
            }
            let p = s.to_act;
            let o = options(&s, 1.0);
            let key = context(&s);
            let t = self.plan.table(key);
            let slot = t.slot(key);
            let row = rows[s.street as usize][p as usize] as usize;
            let pr = if p == self.hero {
                crate::plan::normalize(t.row(slot, row), o.mask)
            } else {
                let f = &self.factors[p as usize][spot(&s)];
                let mut pr = respond(self.plan, key, slot, row, o.mask, f);
                if let Some(big) = Oversize::facing(&s) {
                    big.correct(&mut pr, o.mask, row_rank(s.street, row), f);
                }
                pr
            };
            let mut u = rng.f32();
            let mut pick = A_CALL;
            for a in 0..N_ACT {
                if pr[a] > 0.0 {
                    pick = a;
                    u -= pr[a];
                    if u < 0.0 {
                        break;
                    }
                }
            }
            s.apply(o.act(pick));
        }
        (s.payouts(rank)[me] - (s.paid[me] - paid_now)) as f32
    }
}

/// Opciones que se comparan: las del plan y algún tamaño intermedio. Con `only` solo se admiten
/// esas subidas, que es lo que pasa en las apps donde únicamente se puede pulsar un botón fijo.
fn candidates(s: &State, o: &Options, only: Option<&[i32]>, step: i32) -> Vec<(Act, usize)> {
    let mut v: Vec<(Act, usize)> = (0..N_ACT).filter(|&a| o.has(a)).map(|a| (o.act(a), a)).collect();
    if let (Some(sizes), Some((lo, hi))) = (only, s.legal().raise) {
        v.retain(|x| !matches!(x.0, Act::RaiseTo(_)));
        let gap = |a: usize, to: i32| (((o.to[a] - s.cur_bet).max(1) as f32) / ((to - s.cur_bet).max(1) as f32)).ln().abs();
        for &to in sizes {
            let act = Act::RaiseTo(to.clamp(lo, hi));
            let near = (A_SMALL..N_ACT).filter(|&a| o.has(a)).min_by(|&a, &b| gap(a, to).total_cmp(&gap(b, to)));
            if !v.iter().any(|x| x.0 == act) {
                v.push((act, near.unwrap_or(A_ALLIN)));
            }
        }
        return v;
    }
    if let Some((lo, hi)) = s.legal().raise {
        let after = (s.pot() + o.to_call) as f32;
        let extra: &[(f32, usize)] = if s.street == PREFLOP { &[] } else { &[(0.55, 3), (1.0, 3)] };
        for &(f, a) in extra {
            let to = (s.cur_bet + (f * after) as i32).clamp(lo, hi);
            let near = |x: &(Act, usize)| matches!(x.0, Act::RaiseTo(y) if ((y - s.cur_bet) as f32 / (to - s.cur_bet) as f32 - 1.0).abs() < 0.18);
            if !v.iter().any(near) && (to as f32) < 0.8 * hi as f32 {
                v.push((Act::RaiseTo(to), a));
            }
        }
        // En la mesa se juega con fichas enteras: nada de subir a 13,27.
        for (act, _) in v.iter_mut() {
            if let Act::RaiseTo(to) = act {
                if *to < hi {
                    let near = (*to + step / 2) / step * step;
                    *to = if near < lo { (lo + step - 1) / step * step } else { near }.min(hi);
                }
            }
        }
        for i in (1..v.len()).rev() {
            if v[..i].iter().any(|x| x.0 == v[i].0) {
                v.remove(i);
            }
        }
    }
    v
}

impl<'a> Tracker<'a> {
    /// Decide por el héroe, que debe tener el turno y sus cartas conocidas. `raises` limita las
    /// subidas posibles a esas cantidades. Lo simulado se suma a lo que ya hubiera en `tally`.
    pub fn decide(&self, cfg: &Settings, raises: Option<&[i32]>, tally: &mut Tally) -> Result<Decision, String> {
        let s = &self.state;
        if s.over || s.to_act != self.hero {
            return Err("no es el turno del héroe".into());
        }
        let o = options(s, 1.0);
        let book = self.book(&o).unwrap_or([0.0; N_ACT]);
        let cands = candidates(s, &o, raises, cfg.step.max(1));
        let pot = s.pot();
        let bb = s.bb as f32;
        let spare = cfg.style.allowance(pot as f32 / bb) * bb;
        self.simulate(cfg, &cands, spare, tally)?;
        let choices: Vec<Choice> = cands
            .iter()
            .enumerate()
            .map(|(i, &(act, a))| {
                let n = tally.count[i].max(1) as f64;
                let ev = tally.sum[i] / n;
                Choice {
                    act,
                    ev: ev as f32,
                    se: std_err(&tally.batches[i], None),
                    swing: (tally.squares[i] / n - ev * ev).max(0.0).sqrt() as f32,
                    book: book[a],
                    samples: tally.count[i],
                }
            })
            .collect();
        let score = |i: usize| choices[i].ev + cfg.book_weight * pot as f32 * (choices[i].book + 0.02).ln();
        let alive = |&i: &usize| tally.alive[i];
        let mut standard = (0..cands.len()).filter(alive).max_by(|&a, &b| score(a).total_cmp(&score(b))).unwrap();
        standard = commit_or_shove(s, self.hero, s.bb, &choices, standard);
        let mut best = standard;
        if !cfg.style.is_standard() {
            let entering = s.street == PREFLOP && o.to_call > 0 && s.voluntary & bit(self.hero) == 0;
            let weak = tally.equity() < 0.7 / s.in_hand.count_ones() as f32;
            let liked = |i: usize| {
                let c = &choices[i];
                let t = Traits { variance: (c.swing / bb).powi(2), folds: c.act == Act::Fold, raises: matches!(c.act, Act::RaiseTo(_)) };
                score(i) + bb * cfg.style.bonus(t, pot as f32 / bb, entering, weak)
            };
            best = (0..cands.len())
                .filter(alive)
                .filter(|&i| i == standard || choices[i].ev >= choices[standard].ev - spare)
                .max_by(|&a, &b| liked(a).total_cmp(&liked(b)))
                .unwrap();
        }
        Ok(Decision { best, standard, choices, equity: tally.equity(), to_call: o.to_call, pot })
    }

    /// Calcula cuántas veces gana el héroe contra los rangos actuales, aunque no sea su turno.
    pub fn watch(&self, cfg: &Settings, tally: &mut Tally) -> Result<f32, String> {
        if self.state.over || !self.state.is_in(self.hero) {
            return Err("el héroe ya no está en la mano".into());
        }
        self.simulate(cfg, &[], 0.0, tally)?;
        Ok(tally.equity())
    }

    /// Juega `cfg.samples` manos más con cada opción que siga teniendo posibilidades. `spare` son las
    /// fichas que la manera de jugar permite ceder: las opciones que estén a esa distancia no se descartan.
    /// Tus fichas ahora y la media de los demás al empezar la mano, para contar en premio.
    pub fn prize_curve(&self, p: Prizes) -> Curve {
        let s = &self.state;
        let hero = self.hero as usize;
        let rivals: Vec<f32> = (0..s.n as usize).filter(|&q| q != hero).map(|q| (s.stack[q] + s.paid[q]) as f32).filter(|&x| x > 0.0).collect();
        let me = s.stack[hero] as f32;
        let others = if rivals.is_empty() { me.max(1.0) } else { rivals.iter().sum::<f32>() / rivals.len() as f32 };
        p.curve(me, others)
    }

    fn simulate(&self, cfg: &Settings, cands: &[(Act, usize)], spare: f32, tally: &mut Tally) -> Result<(), String> {
        const BATCH: u32 = 250;
        let s = &self.state;
        let n = cands.len();
        let hole = self.hole.ok_or("faltan las cartas del héroe")?;
        let mut rng = Rng::new(cfg.seed);
        let hero = self.hero as usize;
        let runouts = Runouts::cached(self.plan, self.current_board(), cfg.boards.max(1), &mut rng);
        let opps: Vec<(usize, Alias)> = (0..s.n)
            .filter(|&p| p != self.hero && s.is_in(p))
            .map(|p| Alias::new(&self.ranges[p as usize]).map(|a| (p as usize, a)).ok_or("rango vacío"))
            .collect::<Result<_, _>>()?;
        let play = Playout { plan: self.plan, hero: self.hero, factors: &self.factors };
        let prize = cfg.prizes.map(|p| self.prize_curve(p));
        if tally.sum.len() != n || tally.deals == 0 {
            *tally = Tally { alive: vec![true; n], sum: vec![0.0; n], squares: vec![0.0; n], count: vec![0; n], batches: vec![vec![]; n], ..Default::default() };
        }
        let mut done = 0;
        while done < cfg.samples && (cfg.thorough || !tally.settled()) {
            let mut part = vec![0f64; n];
            let mut squares = vec![0f64; n];
            let mut got = 0;
            for _ in 0..BATCH {
                let Some(d) = self.deal(&runouts, &opps, hole, &mut rng) else { continue };
                got += 1;
                let best = opps.iter().map(|&(p, _)| d.rank[p]).max().unwrap_or(0);
                let shared_by = match d.rank[hero] >= best {
                    true => 1 + opps.iter().filter(|&&(p, _)| d.rank[p] == d.rank[hero]).count() as u8,
                    false => 0,
                };
                if shared_by > 0 {
                    tally.wins += 1.0 / shared_by as f64;
                }
                if got == 1 {
                    tally.example = Some(Example {
                        cards: opps.iter().map(|&(p, _)| (p as u8, combo_cards(d.combo[p] as usize))).collect(),
                        board: (0..52).filter(|&c| d.added >> c & 1 == 1).collect(),
                        shared_by,
                    });
                }
                // Mismas cartas y mismo azar para todas las opciones: así se comparan con mucho menos ruido.
                let seed = rng.next_u64();
                for (i, &(act, _)) in cands.iter().enumerate() {
                    if act == Act::Fold || !(cfg.thorough || tally.alive[i]) {
                        continue;
                    }
                    let mut t = s.clone();
                    t.apply(act);
                    let won = play.run(t, &d.rows, &d.rank, s.paid[hero], &mut Rng::new(seed));
                    let x = prize.map_or(won, |c| c.map(won)) as f64;
                    part[i] += x;
                    squares[i] += x * x;
                }
            }
            done += BATCH;
            if got == 0 {
                return Err("los rangos no dejan ningún reparto posible".into());
            }
            tally.deals += got;
            for i in 0..n {
                if cfg.thorough || tally.alive[i] {
                    tally.sum[i] += part[i];
                    tally.squares[i] += squares[i];
                    tally.count[i] += got;
                    tally.batches[i].push((part[i] / got as f64) as f32);
                }
            }
            let rounds = tally.deals / BATCH;
            if n > 0 && rounds >= 8 && rounds % 4 == 0 {
                drop_losers(tally, spare, cfg.thorough);
            }
        }
        Ok(())
    }

    /// Cartas para todos los rivales y un final de tablero, sin repetir ninguna.
    #[inline]
    fn deal(&self, ro: &Runouts, opps: &[(usize, Alias)], hole: [Card; 2], rng: &mut Rng) -> Option<Deal> {
        let st = self.state.street as usize;
        let mine = crate::cards::combo_index(hole[0], hole[1]);
        let mut d = Deal { rows: [[0; MAXP]; 4], rank: [0; MAXP], combo: [0; MAXP], added: 0 };
        'retry: for _ in 0..60 {
            let (fi, ti, ri, added) = ro.ends[rng.below(ro.ends.len() as u32) as usize];
            if added & COMBO_MASK[mine] != 0 {
                continue;
            }
            d.added = added;
            let mut used = COMBO_MASK[mine] | added;
            let river = &ro.rivers[ri as usize];
            let mut set = |p: usize, c: usize| {
                d.combo[p] = c as u16;
                d.rows[st][p] = self.rows[c];
                if st < 1 {
                    d.rows[1][p] = ro.flops[fi as usize][c];
                }
                if st < 2 {
                    d.rows[2][p] = ro.turns[ti as usize][c];
                }
                d.rows[3][p] = river.rows[c];
                d.rank[p] = river.rank[c];
            };
            for (p, alias) in opps {
                let c = alias.sample(rng);
                if COMBO_MASK[c] & used != 0 {
                    continue 'retry;
                }
                used |= COMBO_MASK[c];
                set(*p, c);
            }
            set(self.hero as usize, mine);
            return Some(d);
        }
        None
    }
}

fn std_err(b: &[f32], minus: Option<&[f32]>) -> f32 {
    let n = b.len();
    if n < 2 {
        return f32::INFINITY;
    }
    let at = |i: usize| b[i] - minus.map_or(0.0, |m| m[i]);
    let mean = (0..n).map(at).sum::<f32>() / n as f32;
    let var = (0..n).map(|i| (at(i) - mean).powi(2)).sum::<f32>() / (n - 1) as f32;
    (var / n as f32).sqrt()
}

/// Descarta las opciones que ya son claramente peores que la mejor. Con `again` se vuelven a juzgar
/// todas, también las descartadas: solo tiene sentido si se han seguido simulando.
fn drop_losers(t: &mut Tally, spare: f32, again: bool) {
    let mean = |i: usize| (t.sum[i] / t.count[i].max(1) as f64) as f32;
    let judged: Vec<usize> = (0..t.alive.len()).filter(|&i| again || t.alive[i]).collect();
    let best = judged.iter().copied().max_by(|&a, &b| mean(a).total_cmp(&mean(b))).unwrap();
    for i in judged {
        t.alive[i] = i == best || mean(best) - mean(i) - spare <= 3.5 * std_err(&t.batches[best], Some(&t.batches[i]));
    }
}

/// Actualiza el perfil y las estadísticas de cada jugador al acabar una mano.
/// `shown` son las cartas enseñadas al final, que afinan mucho lo aprendido.
pub fn learn(plan: &Plan, h: &Hand, shown: &[Option<[Card; 2]>], profiles: &mut [Profile]) -> Result<(), String> {
    let mut t = Tracker::new(plan, h, profiles);
    // Si al final se vieron sus cartas, todo lo que hizo se juzga con esa mano concreta.
    for (p, c) in shown.iter().enumerate().take(t.ranges.len()) {
        if let (Some(c), true) = (c, p != h.hero as usize) {
            let mut r = [0.0; N_COMBOS];
            r[crate::cards::combo_index(c[0], c[1])] = 1.0;
            t.ranges[p] = r;
        }
    }
    let start = t.state.clone();
    let seen = t.replay(&h.actions)?;
    let n = start.n as usize;
    let mut s = start;
    let (mut vpip, mut pfr) = (vec![false; n], vec![false; n]);
    for (o, &a) in seen.iter().zip(&h.actions) {
        let p = o.player as usize;
        if p != h.hero as usize {
            profiles[p].observe(o.spot, o.kind, &o.expected);
        }
        let st = &mut profiles[p].stats;
        if s.street == PREFLOP {
            vpip[p] |= matches!(a, Act::Call | Act::RaiseTo(_));
            pfr[p] |= matches!(a, Act::RaiseTo(_));
        } else {
            let facing = s.to_call(o.player) > 0;
            st.faced += facing as u32;
            match a {
                Act::Fold => st.folded += facing as u32,
                Act::Call => st.calls += 1,
                Act::RaiseTo(_) => st.bets += 1,
                Act::Check => {}
            }
        }
        s.apply(a);
    }
    for p in 0..n {
        let st = &mut profiles[p].stats;
        st.hands += 1;
        st.vpip += vpip[p] as u32;
        st.pfr += pfr[p] as u32;
        st.showdowns += (s.showdown() && s.is_in(p as u8)) as u32;
    }
    Ok(())
}

/// Porcentaje de manos posibles que sigue representando un rango (100 = cualquiera).
/// Es el tamaño efectivo: dos rangos con las mismas manos pero pesos muy desiguales no cuentan igual.
pub fn range_width(r: &Range) -> f32 {
    let sum: f32 = r.iter().sum();
    let sq: f32 = r.iter().map(|x| x * x).sum();
    let possible = r.iter().filter(|&&x| x > 0.0).count().max(1);
    if sum <= 0.0 {
        0.0
    } else {
        100.0 * (sum * sum / sq) / possible as f32
    }
}

/// Peso medio de cada una de las 169 clases en un rango, con la más probable a 1.
pub fn range_grid(r: &Range) -> [f32; 169] {
    let (mut w, mut n) = ([0f32; 169], [0f32; 169]);
    for i in 0..N_COMBOS {
        let c = COMBO_CLASS[i] as usize;
        w[c] += r[i];
        n[c] += 1.0;
    }
    for c in 0..169 {
        w[c] /= n[c];
    }
    let m = w.iter().copied().fold(0.0, f32::max).max(1e-20);
    w.map(|x| x / m)
}

/// Cartas de una combinación.
pub fn combo_cards(i: usize) -> [Card; 2] {
    COMBOS[i]
}

/// ¿Es la opción un all-in?
/// Antes del flop, lo que queda a medias se cambia por todo o nada cuando rinde lo mismo dentro del error de
/// la simulación: una subida que mete un tercio o más de tus fichas te ata al bote (si te suben, ya no puedes
/// retirarte), y con 10 ciegas o menos pagar o subir poco solo te va dejando sin margen. Es la regla de «todo
/// o nada» de los libros de torneo; si lo de en medio rinde claramente más (una trampa con ases), se respeta.
pub fn commit_or_shove(s: &State, hero: u8, bb: i32, choices: &[Choice], best: usize) -> usize {
    let me = hero as usize;
    let chips = s.stack[me] + s.bet[me];
    let b = &choices[best];
    if s.street != PREFLOP || b.act == Act::Fold || is_all_in(s, b.act) {
        return best;
    }
    let committing = matches!(b.act, Act::RaiseTo(x) if 3 * x >= chips);
    if !committing && chips > 10 * bb {
        return best;
    }
    let extreme = |c: &Choice| c.act == Act::Fold || (matches!(c.act, Act::RaiseTo(_)) && is_all_in(s, c.act));
    let other = choices.iter().enumerate().filter(|(_, c)| extreme(c)).max_by(|a, b| a.1.ev.total_cmp(&b.1.ev));
    match other {
        Some((i, c)) if c.ev >= b.ev - 2.0 * c.se.max(b.se) => i,
        _ => best,
    }
}

pub fn is_all_in(s: &State, a: Act) -> bool {
    let p = s.to_act as usize;
    match a {
        Act::RaiseTo(x) => x >= s.bet[p] + s.stack[p] || (A_ALLIN < N_ACT && options(s, 1.0).to[A_ALLIN] == x),
        Act::Call => s.to_call(s.to_act) >= s.stack[p],
        _ => false,
    }
}

//! Enfrenta a varios jugadores durante miles de manos y mide cuánto gana cada uno.
//!
//! Cada reparto se juega tantas veces como jugadores hay, rotando los asientos: todos reciben
//! las mismas cartas en las mismas posiciones y la suerte se compensa casi por completo. Si se llega
//! al all-in con cartas por salir, cuenta la media de muchos finales y no el que habría tocado.

use crate::bots::*;
use farol_core::agent::{board_len, Hand, Settings};
use farol_core::cards::Card;
use farol_core::eval::Eval;
use farol_core::game::{State, MAXP};
use farol_core::human::Human;
use farol_core::plan::Plan;
use farol_core::rng::Rng;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

pub struct Match<'a> {
    pub names: Vec<String>,
    pub plan: &'a Plan,
    pub deals: usize,
    /// Fichas iniciales de cada mano, en ciegas grandes.
    pub depth: f32,
    pub cfg: Settings,
    pub threads: usize,
    pub seed: u64,
    /// Comparar también lo que Farol esperaba ganar con lo que ganó.
    pub forecast: bool,
}

pub fn make<'a>(name: &str, plan: &'a Plan, cfg: Settings, people: usize) -> Option<Box<dyn Player + 'a>> {
    Some(match name {
        "farol" => Box::new(Farol::new(plan, cfg, true, people)),
        "farol-sin-aprender" => Box::new(Farol::new(plan, cfg, false, people)),
        "libro" => Box::new(Book(plan)),
        "azar" => Box::new(Chaos),
        _ => Box::new(Human::by_name(name)?),
    })
}

/// Finales que se promedian cuando la mano se decide con cartas por salir.
const RUNOUTS: usize = 200;

/// Lo que cobra cada asiento, de media, si se enseñan cartas a partir de este tablero.
fn showdown(s: &State, deck: &[Card], known: usize, rng: &mut Rng) -> Vec<f64> {
    let n = s.n as usize;
    let used = deck.iter().skip(5).chain(&deck[..known]).fold(0u64, |m, &c| m | 1 << c);
    let runs = if known == 5 { 1 } else { RUNOUTS };
    let mut won = vec![0.0; n];
    for _ in 0..runs {
        let mut board = [0; 5];
        board[..known].copy_from_slice(&deck[..known]);
        rng.deal(&mut used.clone(), &mut board[known..]);
        let mut rank = [0u16; MAXP];
        for p in (0..n).filter(|&p| s.is_in(p as u8)) {
            let mut all = [0; 7];
            all[..5].copy_from_slice(&board);
            all[5..].copy_from_slice(&deck[5 + 2 * p..7 + 2 * p]);
            rank[p] = Eval::get().eval(&all);
        }
        for (w, x) in won.iter_mut().zip(s.payouts(&rank)) {
            *w += x as f64 / runs as f64;
        }
    }
    won
}

/// Juega una mano y devuelve lo ganado en cada asiento.
pub fn play(players: &mut [Box<dyn Player + '_>], who: &[usize], stacks: &[i32], button: u8, deck: &[Card], rng: &mut Rng) -> Vec<f64> {
    let n = who.len();
    let board = &deck[..5];
    let hole = |p: usize| [deck[5 + 2 * p], deck[6 + 2 * p]];
    let mut h = Hand {
        stacks: stacks.to_vec(),
        button,
        sb: 50,
        bb: 100,
        ante: 0,
        bb_ante: 0,
        hero: 0,
        hole: None,
        board: vec![],
        actions: vec![],
    };
    let mut s = h.initial_state();
    let mut known = 0;
    while !s.over {
        known = board_len(s.street);
        h.board = board[..known].to_vec();
        let p = s.to_act as usize;
        h.hero = p as u8;
        let a = players[who[p]].act(&View { hand: &h, state: &s, hole: hole(p), who }, rng);
        s.try_apply(a).unwrap_or_else(|e| panic!("{e}: {a:?} en {s:?}"));
        h.actions.push(a);
    }
    h.board = board.to_vec();
    let mut shown = vec![None; n];
    let won = if s.showdown() {
        for p in (0..n).filter(|&p| s.is_in(p as u8)) {
            shown[p] = Some(hole(p));
        }
        showdown(&s, deck, known, rng)
    } else {
        s.payouts(&[0; MAXP])[..n].iter().map(|&x| x as f64).collect()
    };
    for p in 0..n {
        h.hero = p as u8;
        h.hole = Some(hole(p));
        players[who[p]].end(&h, &shown, who, &won, &s.paid[..n]);
    }
    (0..n).map(|p| won[p] - s.paid[p] as f64).collect()
}

/// Media y error estándar de cada jugador, en ciegas grandes cada 100 manos, cuánto baila cada mano, y los pronósticos de Farol.
pub fn run(m: &Match) -> (Vec<(f64, f64, f64)>, Forecast) {
    let n = m.names.len();
    let next = AtomicUsize::new(0);
    let acc = Mutex::new((vec![(0f64, 0f64, 0usize, 0f64); n], Forecast::default()));
    std::thread::scope(|sc| {
        for _ in 0..m.threads {
            sc.spawn(|| {
                let mut players: Vec<_> =
                    m.names.iter().map(|x| make(x, m.plan, m.cfg, n).unwrap_or_else(|| panic!("jugador desconocido: {x}"))).collect();
                let mut local = vec![(0f64, 0f64, 0usize, 0f64); n];
                loop {
                    let d = next.fetch_add(1, Ordering::Relaxed);
                    if d >= m.deals {
                        break;
                    }
                    let mut rng = Rng::new(m.seed.wrapping_mul(1_000_003) + d as u64);
                    let mut deck = vec![0u8; 5 + 2 * n];
                    rng.deal(&mut 0, &mut deck);
                    let stacks = vec![(m.depth * 100.0) as i32; n];
                    let mut sum = vec![0f64; n];
                    for r in 0..n {
                        let who: Vec<usize> = (0..n).map(|p| (p + r) % n).collect();
                        let res = play(&mut players, &who, &stacks, (d % n) as u8, &deck, &mut rng);
                        for p in 0..n {
                            sum[who[p]] += res[p];
                            local[who[p]].3 += (res[p] / 100.0).powi(2);
                        }
                    }
                    for (l, &x) in local.iter_mut().zip(&sum) {
                        // Ciegas grandes cada 100 manos en este reparto.
                        let v = x / n as f64;
                        l.0 += v;
                        l.1 += v * v;
                        l.2 += 1;
                    }
                }
                let mut a = acc.lock().unwrap();
                for (t, l) in a.0.iter_mut().zip(&local) {
                    t.0 += l.0;
                    t.1 += l.1;
                    t.2 += l.2;
                    t.3 += l.3;
                }
                players.iter().filter_map(|p| p.forecast()).for_each(|f| a.1.merge(f));
            });
        }
    });
    let (a, forecast) = acc.into_inner().unwrap();
    let results = a
        .iter()
        .map(|&(s, q, k, sq)| {
            let mean = s / k as f64;
            (mean, ((q / k as f64 - mean * mean) / (k as f64 - 1.0)).sqrt(), (sq / (k * n) as f64).sqrt())
        })
        .collect();
    (results, forecast)
}

pub fn report(m: &Match) {
    let t = std::time::Instant::now();
    let (r, forecast) = run(m);
    println!("{} manos ({} repartos × {} asientos), {} ciegas por jugador, {:.0} s", m.deals * m.names.len(), m.deals, m.names.len(), m.depth, t.elapsed().as_secs_f64());
    for (name, (mean, se, swing)) in m.names.iter().zip(&r) {
        println!("  {name:<20} {mean:>8.1} bb/100  ± {:<7.1} altibajos {swing:>5.1} bb por mano", 1.96 * se);
    }
    if m.forecast {
        println!("  Lo que Farol esperaba de cada jugada y lo que ganó, en ciegas:");
        for (street, row) in ["preflop", "flop", "turn", "river"].iter().zip(&forecast.0) {
            for (kind, t) in MOVES.iter().zip(row).skip(1).filter(|x| x.1.n > 1.0) {
                let gap = (t.real - t.expected) / t.n;
                let se = ((t.squares / t.n - gap * gap) / t.n).sqrt();
                println!("  {street:<8} {kind:<12} {:>7} veces  esperaba {:>7.2}  ganó {:>7.2}  diferencia {gap:>+6.2} ± {:.2}", t.n, t.expected / t.n, t.real / t.n, 1.96 * se);
            }
        }
    }
}

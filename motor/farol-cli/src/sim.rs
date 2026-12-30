//! Enfrenta a varios jugadores durante miles de manos y mide cuánto gana cada uno.
//!
//! Cada reparto se juega tantas veces como jugadores hay, rotando los asientos: todos reciben
//! las mismas cartas en las mismas posiciones y la suerte se compensa casi por completo.

use crate::bots::*;
use farol_core::agent::{board_len, Hand, Settings};
use farol_core::cards::Card;
use farol_core::eval::Eval;
use farol_core::game::MAXP;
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

/// Juega una mano y devuelve lo ganado en cada asiento.
pub fn play(players: &mut [Box<dyn Player + '_>], who: &[usize], stacks: &[i32], button: u8, deck: &[Card], rng: &mut Rng) -> Vec<i32> {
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
    while !s.over {
        h.board = board[..board_len(s.street)].to_vec();
        let p = s.to_act as usize;
        h.hero = p as u8;
        let a = players[who[p]].act(&View { hand: &h, state: &s, hole: hole(p), who }, rng);
        s.try_apply(a).unwrap_or_else(|e| panic!("{e}: {a:?} en {s:?}"));
        h.actions.push(a);
    }
    h.board = board.to_vec();
    let mut rank = [0u16; MAXP];
    let mut shown = vec![None; n];
    if s.showdown() {
        for p in (0..n).filter(|&p| s.is_in(p as u8)) {
            let c = hole(p);
            rank[p] = Eval::get().eval(&[board[0], board[1], board[2], board[3], board[4], c[0], c[1]]);
            shown[p] = Some(c);
        }
    }
    let won = s.payouts(&rank);
    for p in 0..n {
        h.hero = p as u8;
        h.hole = Some(hole(p));
        players[who[p]].end(&h, &shown, who);
    }
    (0..n).map(|p| won[p] - s.paid[p]).collect()
}

/// Media y error estándar de cada jugador, en ciegas grandes cada 100 manos.
pub fn run(m: &Match) -> Vec<(f64, f64)> {
    let n = m.names.len();
    let next = AtomicUsize::new(0);
    let acc = Mutex::new(vec![(0f64, 0f64, 0usize); n]);
    std::thread::scope(|sc| {
        for _ in 0..m.threads {
            sc.spawn(|| {
                let mut players: Vec<_> =
                    m.names.iter().map(|x| make(x, m.plan, m.cfg, n).unwrap_or_else(|| panic!("jugador desconocido: {x}"))).collect();
                let mut local = vec![(0f64, 0f64, 0usize); n];
                loop {
                    let d = next.fetch_add(1, Ordering::Relaxed);
                    if d >= m.deals {
                        break;
                    }
                    let mut rng = Rng::new(m.seed.wrapping_mul(1_000_003) + d as u64);
                    let mut deck = vec![0u8; 5 + 2 * n];
                    rng.deal(&mut 0, &mut deck);
                    let stacks = vec![(m.depth * 100.0) as i32; n];
                    let mut sum = vec![0i32; n];
                    for r in 0..n {
                        let who: Vec<usize> = (0..n).map(|p| (p + r) % n).collect();
                        let res = play(&mut players, &who, &stacks, (d % n) as u8, &deck, &mut rng);
                        for p in 0..n {
                            sum[who[p]] += res[p];
                        }
                    }
                    for (l, &x) in local.iter_mut().zip(&sum) {
                        // Ciegas grandes cada 100 manos en este reparto.
                        let v = x as f64 / n as f64;
                        l.0 += v;
                        l.1 += v * v;
                        l.2 += 1;
                    }
                }
                let mut a = acc.lock().unwrap();
                for (t, l) in a.iter_mut().zip(&local) {
                    t.0 += l.0;
                    t.1 += l.1;
                    t.2 += l.2;
                }
            });
        }
    });
    let a = acc.into_inner().unwrap();
    a.iter()
        .map(|&(s, q, k)| {
            let mean = s / k as f64;
            (mean, ((q / k as f64 - mean * mean) / (k as f64 - 1.0)).sqrt())
        })
        .collect()
}

pub fn report(m: &Match) {
    let t = std::time::Instant::now();
    let r = run(m);
    println!("{} manos ({} repartos × {} asientos), {} ciegas por jugador, {:.0} s", m.deals * m.names.len(), m.deals, m.names.len(), m.depth, t.elapsed().as_secs_f64());
    for (name, (mean, se)) in m.names.iter().zip(&r) {
        println!("  {name:<20} {mean:>8.1} bb/100  ± {:.1}", 1.96 * se);
    }
}

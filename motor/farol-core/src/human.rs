//! Jugadores de estilo humano, con reglas sencillas: fuerza de la mano, precio y manías.
//!
//! No usan nada del plan entrenado. Sirven para medir a Farol contra algo que no sea él mismo
//! y como rivales con personalidad en la mesa de práctica.

use crate::cards::{cards_mask, class169, class_combos, make_card, Card};
use crate::eval::Eval;
use crate::game::{Act, State, PREFLOP};
use crate::rng::Rng;
use std::sync::OnceLock;

/// Posición de cada clase entre todas las manos iniciales: 0 = la mejor, 1 = la peor.
pub fn hand_order() -> &'static [f32; 169] {
    static O: OnceLock<[f32; 169]> = OnceLock::new();
    O.get_or_init(|| {
        let mut rng = Rng::new(99);
        let mut v: Vec<(f32, usize)> = (0..169)
            .map(|c| {
                let (x, y) = (c / 13, c % 13);
                let hole = if x > y {
                    [make_card(x as u8, 0), make_card(y as u8, 0)]
                } else {
                    [make_card(x as u8, 0), make_card(y as u8, 1)]
                };
                (equity(hole, &[], 2, 6000, &mut rng), c)
            })
            .collect();
        v.sort_by(|a, b| b.0.total_cmp(&a.0));
        let mut out = [0.0; 169];
        let mut seen = 0.0;
        for (_, c) in v {
            let w = class_combos(c) as f32 / 1326.0;
            out[c] = seen + w / 2.0;
            seen += w;
        }
        out
    })
}

/// Probabilidad de ganar contra `opps` manos al azar.
pub fn equity(hole: [Card; 2], board: &[Card], opps: usize, samples: u32, rng: &mut Rng) -> f32 {
    let ev = Eval::get();
    let known = cards_mask(&hole) | cards_mask(board);
    let mut total = 0.0;
    for _ in 0..samples {
        let mut dead = known;
        let mut all = [0u8; 7];
        all[..board.len()].copy_from_slice(board);
        rng.deal(&mut dead, &mut all[board.len()..5]);
        all[5..].copy_from_slice(&hole);
        let me = ev.eval(&all);
        let (mut best, mut ties) = (true, 1.0);
        for _ in 0..opps {
            rng.deal(&mut dead, &mut all[5..]);
            let r = ev.eval(&all);
            if r > me {
                best = false;
                break;
            }
            ties += (r == me) as u8 as f32;
        }
        if best {
            total += 1.0 / ties;
        }
    }
    total / samples as f32
}

/// Jugador de estilo humano.
#[derive(Clone, Copy)]
pub struct Human {
    /// Fracción de manos con las que entra y con las que sube.
    vpip: f32,
    pfr: f32,
    /// Cuánto paga de más (positivo) o de menos (negativo) respecto a lo que pide el precio.
    sticky: f32,
    /// Con qué frecuencia apuesta sus manos buenas, y con qué frecuencia va de farol.
    aggression: f32,
    bluff: f32,
}

pub const TYPES: [(&str, Human); 5] = [
    ("roca", Human { vpip: 0.14, pfr: 0.10, sticky: -0.06, aggression: 0.55, bluff: 0.02 }),
    ("pagador", Human { vpip: 0.55, pfr: 0.05, sticky: 0.20, aggression: 0.25, bluff: 0.02 }),
    ("maniaco", Human { vpip: 0.60, pfr: 0.42, sticky: 0.10, aggression: 0.90, bluff: 0.45 }),
    ("amigo", Human { vpip: 0.38, pfr: 0.13, sticky: 0.07, aggression: 0.50, bluff: 0.12 }),
    ("serio", Human { vpip: 0.24, pfr: 0.18, sticky: 0.0, aggression: 0.75, bluff: 0.22 }),
];

fn raise(s: &State, to: f32) -> Act {
    let l = s.legal();
    match l.raise {
        Some((lo, hi)) => {
            let to = (to as i32).clamp(lo, hi);
            Act::RaiseTo(if to as f32 > 0.7 * hi as f32 { hi } else { to })
        }
        None => passive(s),
    }
}

pub fn passive(s: &State) -> Act {
    if s.legal().to_call > 0 {
        Act::Call
    } else {
        Act::Check
    }
}

fn give_up(s: &State) -> Act {
    if s.legal().to_call > 0 {
        Act::Fold
    } else {
        Act::Check
    }
}

impl Human {
    pub fn by_name(name: &str) -> Option<Human> {
        TYPES.iter().find(|t| t.0 == name).map(|t| t.1)
    }

    /// Decide por quien tiene el turno en `s`.
    pub fn play(&self, s: &State, hole: [Card; 2], board: &[Card], rng: &mut Rng) -> Act {
        let bb = s.bb as f32;
        let tc = s.legal().to_call as f32;
        let pot = s.pot() as f32;
        if s.street == PREFLOP {
            let pct = hand_order()[class169(hole[0], hole[1])] + 0.03 * rng.normal();
            // En las últimas posiciones se juega algo más.
            let late = if s.behind(s.to_act) <= 3 { 1.2 } else { 0.9 };
            if s.raises == 0 {
                return if pct < self.pfr * late {
                    raise(s, bb * (2.5 + 1.5 * rng.f32() + s.callers as f32))
                } else if pct < self.vpip * late {
                    passive(s)
                } else {
                    give_up(s)
                };
            }
            // Cuanto más cara es la subida, menos manos la aguantan.
            let cost = tc / bb;
            let shrink = (3.0 / cost.max(1.0)).powf(0.5).min(1.3) * if s.raises >= 2 { 0.45 } else { 0.75 };
            return if pct < self.pfr * if s.raises >= 2 { 0.14 } else { 0.25 } {
                raise(s, s.cur_bet as f32 * 3.0)
            } else if pct < self.vpip * shrink {
                passive(s)
            } else {
                give_up(s)
            };
        }
        let opps = s.in_hand.count_ones() as usize - 1;
        let eq = equity(hole, board, opps, 120, rng);
        let fair = 1.0 / (opps + 1) as f32;
        if tc == 0.0 {
            let size = pot * (0.4 + 0.5 * rng.f32());
            return if eq > fair + 0.18 && rng.f32() < self.aggression || rng.f32() < self.bluff * 0.6 {
                raise(s, s.cur_bet as f32 + size)
            } else {
                Act::Check
            };
        }
        let need = tc / (pot + tc);
        // Quien apuesta lleva más que una mano al azar: se descuenta algo de la probabilidad calculada.
        let fear = 0.10 + 0.05 * (s.raises as f32 - 1.0);
        if eq > 0.82 && rng.f32() < self.aggression || rng.f32() < self.bluff * 0.15 {
            raise(s, s.cur_bet as f32 + (pot + tc) * (0.6 + 0.5 * rng.f32()))
        } else if eq - fear + self.sticky > need {
            Act::Call
        } else {
            Act::Fold
        }
    }
}

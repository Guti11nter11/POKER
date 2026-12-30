//! Abstracción de situaciones: qué acciones se consideran y a qué "contexto" pertenece cada decisión.
//!
//! La estrategia no memoriza secuencias concretas de apuestas. Resume la situación en los
//! rasgos que de verdad cambian la decisión (posición, precio, profundidad, agresión
//! mostrada…), y por eso una sola tabla sirve para mesas de 2 a 9 jugadores, cualquier
//! tamaño de fichas y apuestas raras que no aparecen en ningún manual.

use crate::game::{bit, Act, State, NOBODY, PREFLOP, TURN};

pub const N_ACT: usize = 6;
pub const A_FOLD: usize = 0;
/// Pasar o igualar.
pub const A_CALL: usize = 1;
pub const A_SMALL: usize = 2;
pub const A_MED: usize = 3;
pub const A_BIG: usize = 4;
pub const A_ALLIN: usize = 5;

/// Acciones abstractas disponibles. `to[a]` es el total al que se sube en las agresivas.
#[derive(Clone, Copy, Debug)]
pub struct Options {
    pub mask: u8,
    pub to: [i32; N_ACT],
    pub to_call: i32,
}

impl Options {
    #[inline(always)]
    pub fn has(&self, a: usize) -> bool {
        self.mask >> a & 1 == 1
    }

    #[inline(always)]
    pub fn act(&self, a: usize) -> Act {
        match a {
            A_FOLD => Act::Fold,
            A_CALL if self.to_call == 0 => Act::Check,
            A_CALL => Act::Call,
            _ => Act::RaiseTo(self.to[a]),
        }
    }
}

/// Mayor cantidad que algún rival todavía puede igualar en esta ronda.
#[inline]
pub fn max_opp_to(s: &State, p: u8) -> i32 {
    let mut m = 0;
    for q in 0..s.n {
        if q != p && s.can_act & bit(q) != 0 {
            m = m.max(s.bet[q as usize] + s.stack[q as usize]);
        }
    }
    m
}

/// Fichas efectivas de la mano (lo máximo que se puede perder contra alguien), en ciegas grandes.
#[inline]
pub fn eff_bb(s: &State, p: u8) -> f32 {
    let mut m = 0;
    for q in 0..s.n {
        if q != p && s.is_in(q) {
            m = m.max(s.total(q));
        }
    }
    m.min(s.total(p)) as f32 / s.bb as f32
}

/// Opciones abstractas del jugador que tiene el turno. `jitter` escala los tamaños (1.0 = los de libro);
/// el entrenamiento lo varía para que la estrategia sepa responder a apuestas de cualquier tamaño.
pub fn options(s: &State, jitter: f32) -> Options {
    let p = s.to_act;
    let l = s.legal();
    let mut o = Options { mask: 1 << A_CALL, to: [0; N_ACT], to_call: l.to_call };
    if l.to_call > 0 {
        o.mask |= 1 << A_FOLD;
    }
    let Some((lo, hi)) = l.raise else { return o };
    let all_in = max_opp_to(s, p).clamp(lo, hi);
    let pot = s.pot() as f32;
    let after = pot + l.to_call as f32;
    let cur = s.cur_bet as f32;
    let bb = s.bb as f32;
    let behind = (all_in - s.bet[p as usize]) as f32;
    let mut size = [0.0f32; N_ACT];
    let allow_all_in;
    if s.street == PREFLOP {
        let eff = eff_bb(s, p);
        if s.raises == 0 {
            let limpers = s.callers as f32;
            let blind = s.n > 2 && (p == s.sb_seat() || p == s.bb_seat());
            let base = if eff < 14.0 { 2.1 } else { 2.5 } + if blind { 0.6 } else { 0.0 };
            size[A_SMALL] = (base + limpers) * bb;
            size[A_MED] = (base * 1.65 + 1.25 * limpers) * bb;
            allow_all_in = eff <= 28.0;
        } else {
            let ip = s.post_order(p) > s.post_order(s.aggressor);
            let (a, b) = match (s.raises, ip) {
                (1, true) => (0.70, 1.25),
                (1, false) => (0.92, 1.45),
                _ => (0.50, 0.85),
            };
            if s.raises <= 3 {
                size[A_SMALL] = cur + a * after;
                size[A_MED] = cur + b * after;
            }
            allow_all_in = eff <= 45.0 || s.raises >= 2;
        }
    } else if s.cur_bet == 0 {
        size[A_SMALL] = 0.33 * pot;
        size[A_MED] = 0.75 * pot;
        if s.street >= TURN {
            size[A_BIG] = 1.5 * pot;
        }
        allow_all_in = behind <= 2.6 * pot;
    } else {
        if s.raises < 3 {
            size[A_SMALL] = cur + 0.5 * after;
            size[A_MED] = cur + 1.0 * after;
        }
        allow_all_in = behind <= 3.2 * after || s.raises >= 3;
    }
    let mut last = 0;
    for a in [A_SMALL, A_MED, A_BIG] {
        if size[a] <= 0.0 {
            continue;
        }
        let to = ((cur + (size[a] - cur) * jitter).round() as i32).max(lo);
        // Los tamaños que ya comprometen casi todas las fichas se funden con el all-in.
        let committed = to as f32 >= 0.72 * all_in as f32;
        if to <= last || (committed && allow_all_in) || to > hi {
            continue;
        }
        o.to[a] = to;
        o.mask |= 1 << a;
        last = to;
    }
    if allow_all_in || last == 0 {
        o.to[A_ALLIN] = all_in;
        o.mask |= 1 << A_ALLIN;
    }
    o
}

#[inline(always)]
fn level(x: f32, edges: &[f32]) -> u32 {
    let mut k = 0;
    while k < edges.len() && x >= edges[k] {
        k += 1;
    }
    k as u32
}

const EFF: [f32; 12] = [4.0, 6.0, 8.0, 10.0, 13.0, 17.0, 22.0, 30.0, 45.0, 75.0, 130.0, 210.0];
const EFF_COARSE: [f32; 7] = [8.0, 13.0, 22.0, 45.0, 75.0, 130.0, 210.0];
const PRICE_PRE: [f32; 8] = [0.30, 0.40, 0.50, 0.60, 0.66, 0.73, 0.81, 0.90];
const PRICE_POST: [f32; 5] = [0.18, 0.29, 0.42, 0.54, 0.68];
const SPR: [f32; 7] = [0.02, 0.4, 0.9, 1.8, 3.5, 7.0, 14.0];
const SPR_MULTI: [f32; 5] = [0.02, 0.6, 1.6, 4.0, 9.0];

/// Identificador compacto de la situación del jugador que tiene el turno.
/// El bit 31 distingue preflop (0) de postflop (1).
#[inline]
pub fn context(s: &State) -> u32 {
    if s.street == PREFLOP {
        preflop_context(s)
    } else {
        postflop_context(s)
    }
}

/// Papel del jugador preflop: sin entrar, ciega pequeña, ciega grande, ya pagó, ya subió.
fn role(s: &State, p: u8) -> u32 {
    if s.aggr[p as usize] > 0 {
        4
    } else if s.voluntary & bit(p) != 0 {
        3
    } else if p == s.bb_seat() {
        2
    } else if p == s.sb_seat() {
        1
    } else {
        0
    }
}

fn preflop_context(s: &State) -> u32 {
    let p = s.to_act;
    let r = s.raises.min(4) as u32;
    let role = role(s, p);
    let behind = s.behind(p) as u32;
    let pot = s.pot();
    let my_order = s.post_order(p);
    let dead: i32 = pot - s.bet[..s.n as usize].iter().sum::<i32>();
    let ante = (dead as f32 > 0.4 * s.bb as f32) as u32;
    if r == 0 {
        // Nadie ha subido: importa cuántos quedan por hablar y cuántos han entrado pagando.
        let last = (0..s.n).all(|q| q == p || !s.is_in(q) || s.post_order(q) < my_order) as u32;
        let eff = level(eff_bb(s, p), &EFF);
        return role << 3 | behind.min(8) << 6 | (s.callers.min(3) as u32) << 10 | last << 12 | eff << 13 | ante << 17;
    }
    let agg = s.aggressor;
    let ip = (my_order > s.post_order(agg)) as u32;
    let opener = match s.opener_behind {
        0 | 1 => 0,
        2 => 1,
        3 => 2,
        4 | 5 => 3,
        _ => 4,
    };
    let tc = s.to_call(p) as f32;
    let price = level(tc / pot as f32, &PRICE_PRE);
    let eff_x = s.total(p).min(s.total(agg)) as f32 / s.bb as f32;
    let base = r | role << 3 | ip << 12 | opener << 18 | price << 21;
    if r == 1 {
        base | behind.min(3) << 6 | (s.callers.min(2) as u32) << 10 | level(eff_x, &EFF) << 13 | ante << 17
    } else {
        base | behind.min(1) << 6 | (s.callers.min(1) as u32) << 10 | level(eff_x, &EFF_COARSE) << 13
    }
}

fn postflop_context(s: &State) -> u32 {
    let p = s.to_act;
    let i = p as usize;
    let opps = s.in_hand.count_ones() - 1;
    let my_order = s.post_order(p);
    let pot = s.pot() as f32;
    let tc = s.to_call(p);
    let after = pot + tc as f32;
    let (mut later, mut opp_stack, mut vagg) = (0u32, 0, 0u8);
    for q in 0..s.n {
        if q == p || !s.is_in(q) {
            continue;
        }
        vagg = vagg.max(s.aggr[q as usize]);
        if s.can_act & bit(q) != 0 {
            later += (s.post_order(q) > my_order) as u32;
            // Lo que le quedará al rival cuando iguale la apuesta actual.
            let left = s.stack[q as usize] - (s.cur_bet - s.bet[q as usize]).max(0);
            opp_stack = opp_stack.max(left);
        }
    }
    let left = (s.stack[i] - tc).min(opp_stack).max(0) as f32 / after;
    let price = if tc == 0 { 0 } else { 1 + level(tc as f32 / pot, &PRICE_POST) };
    let raises = s.raises.min(2) as u32;
    let base = 1 << 31 | (s.street as u32 - 1) | opps.min(3) << 2 | raises << 4 | price << 6;
    if opps == 1 {
        base | later.min(1) << 9
            | level(left, &SPR) << 11
            | (vagg.min(3) as u32) << 14
            | (s.aggr[i].min(2) as u32) << 16
            | (s.prev_checked as u32) << 18
    } else {
        base | later.min(2) << 9
            | level(left, &SPR_MULTI) << 11
            | (vagg.min(2) as u32) << 14
            | (s.aggr[i].min(1) as u32) << 16
            | (s.callers.min(1) as u32) << 18
    }
}

/// ¿Tuvo la iniciativa (última agresión) antes de esta ronda?
pub fn has_initiative(s: &State, p: u8) -> bool {
    s.initiative != NOBODY && s.initiative == p
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rng::Rng;

    /// Todas las acciones abstractas son legales, en cualquier estado alcanzable.
    #[test]
    fn options_are_always_legal() {
        let mut rng = Rng::new(11);
        let mut seen = std::collections::HashSet::new();
        for _ in 0..40_000 {
            let n = 2 + rng.below(8) as usize;
            let stacks: Vec<i32> = (0..n).map(|_| 50 + (rng.f32().powi(3) * 30_000.0) as i32).collect();
            let mut s = State::new(&stacks, rng.below(n as u32) as u8, 50, 100, 0, if rng.below(3) == 0 { 100 } else { 0 });
            while !s.over {
                let o = options(&s, 0.6 + rng.f32());
                seen.insert(context(&s));
                assert_ne!(o.mask, 0);
                let mut prev = 0;
                for a in 0..N_ACT {
                    if o.has(a) {
                        s.clone().try_apply(o.act(a)).unwrap_or_else(|e| panic!("{a} {e} {s:?} {o:?}"));
                        if a >= A_SMALL {
                            assert!(o.to[a] > prev, "tamaños crecientes: {o:?}");
                            prev = o.to[a];
                        }
                    }
                }
                let a = loop {
                    let a = rng.below(N_ACT as u32) as usize;
                    if o.has(a) && (a != A_FOLD || rng.below(3) == 0) {
                        break a;
                    }
                };
                s.apply(o.act(a));
            }
        }
        assert!(seen.len() > 3000);
    }
}

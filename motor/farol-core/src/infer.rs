//! Reconstruye las acciones de una mano a partir de lo que se ve en la mesa.
//!
//! La pantalla de una app (o lo que cuenta el usuario) enseña fichas, apuestas y quién sigue
//! dentro, pero no el orden de lo ocurrido. A partir de la última situación conocida se busca la
//! secuencia de acciones más natural que lleva hasta lo que se ve ahora. Cuanto más a menudo se
//! mira la mesa, menos hay que suponer: lo normal es que falte una sola acción.

use crate::game::{bit, Act, State, PREFLOP};

/// Lo que se ve de la mesa en un momento dado. Los asientos son los de `State`.
#[derive(Clone, Debug)]
pub struct Snapshot {
    pub street: u8,
    /// Siguen con cartas.
    pub in_hand: u16,
    /// Apostado en la ronda actual por cada jugador.
    pub bets: Vec<i32>,
    /// Aportado antes de esta ronda por cada jugador que sigue dentro (`None` si no se sabe).
    pub before: Vec<Option<i32>>,
    /// Bote sin contar las apuestas de la ronda actual, si se sabe.
    pub pot_before: Option<i32>,
    /// Quién tiene el turno, si se sabe.
    pub to_act: Option<u8>,
}

/// Acciones que faltan para pasar de `state` a lo que muestra `snap`.
pub fn infer(state: &State, snap: &Snapshot) -> Result<Vec<Act>, String> {
    let mut s = state.clone();
    let mut out = Vec::new();
    if snap.street < s.street {
        return Err("la mesa muestra una ronda anterior a la conocida: es otra mano".into());
    }
    if let Some(t) = snap.to_act {
        if snap.in_hand & bit(t) == 0 {
            return Err("tiene el turno alguien que no sigue en la mano".into());
        }
    }
    let target = before_targets(&s, snap);
    for _ in 0..200 {
        if s.over {
            return if snap.in_hand.count_ones() > 1 && s.street < snap.street {
                // Todos all-in: las cartas que faltan salen solas.
                Ok(out)
            } else if s.in_hand == snap.in_hand || snap.in_hand.count_ones() <= 1 {
                Ok(out)
            } else {
                Err("la mano terminaría antes de llegar a lo que se ve".into())
            };
        }
        let act = if s.street == snap.street { current_street(&s, snap) } else { past_street(&s, snap, &target) };
        let Some(act) = act else { return Ok(out) };
        let act = legalize(&s, act);
        s.apply(act);
        out.push(act);
        if !s.over && s.street > snap.street {
            return Err("las apuestas que se ven no cuadran con quién tiene el turno".into());
        }
    }
    Err("no se encuentra una secuencia de acciones coherente con la mesa".into())
}

/// Cuánto debía llevar puesto cada jugador al empezar la ronda actual.
fn before_targets(s: &State, snap: &Snapshot) -> Vec<i32> {
    let n = s.n as usize;
    let inside = |p: usize| snap.in_hand & bit(p as u8) != 0;
    let alive = (0..n).filter(|&p| inside(p)).count().max(1) as i32;
    // Sin datos por jugador, el bote se reparte a partes iguales entre quienes siguen,
    // descontando lo que dejaron las ciegas y los que se fueron.
    let share = snap.pot_before.map(|pot| {
        let dead: i32 = (0..n).filter(|&p| !inside(p)).map(|p| s.paid[p]).sum();
        (pot - dead).max(0) / alive
    });
    (0..n)
        .map(|p| {
            let known = snap.before.get(p).copied().flatten().or(share).unwrap_or(s.paid[p]);
            known.clamp(s.paid[p], s.total(p as u8))
        })
        .collect()
}

/// Acción en la ronda que se está viendo. `None` cuando ya se ha llegado a la situación actual.
fn current_street(s: &State, snap: &Snapshot) -> Option<Act> {
    let p = s.to_act;
    let i = p as usize;
    let tc = s.to_call(p);
    let seen = snap.bets.get(i).copied().unwrap_or(0);
    if snap.in_hand & bit(p) == 0 {
        return Some(Act::Fold);
    }
    if seen > s.cur_bet {
        return Some(Act::RaiseTo(seen));
    }
    if seen > s.bet[i] {
        return Some(Act::Call);
    }
    // No ha puesto nada nuevo: o es su turno, o ha pasado.
    if snap.to_act == Some(p) && settled(s, snap) {
        return None;
    }
    if tc > 0 {
        // Si ya habla otro y este sigue dentro, como mínimo ha igualado, aunque no se vea su apuesta.
        return snap.to_act.filter(|&t| t != p).map(|_| Act::Call);
    }
    match snap.to_act {
        // Si nadie más ha hecho nada y no se sabe de quién es el turno, es el suyo.
        None if settled(s, snap) => None,
        _ => Some(Act::Check),
    }
}

/// ¿Coinciden ya las apuestas y los jugadores con lo que se ve?
fn settled(s: &State, snap: &Snapshot) -> bool {
    s.in_hand == snap.in_hand && (0..s.n as usize).all(|q| snap.bets.get(q).copied().unwrap_or(0) <= s.bet[q])
}

/// Acción en una ronda que ya terminó: hay que igualar lo que se sabe que se puso.
fn past_street(s: &State, snap: &Snapshot, target: &[i32]) -> Option<Act> {
    let p = s.to_act;
    let i = p as usize;
    let tc = s.to_call(p);
    let last_chance = s.street + 1 == snap.street;
    if snap.in_hand & bit(p) == 0 {
        // Quien ya no está se retira al afrontar una apuesta, o como tarde en la última ronda pasada.
        return Some(if tc > 0 || last_chance { Act::Fold } else { Act::Check });
    }
    let need = target[i] - s.paid[i];
    if need <= tc {
        return Some(if tc > 0 { Act::Call } else { Act::Check });
    }
    let to = s.bet[i] + need;
    if s.street == PREFLOP && s.raises == 0 && to as f32 > 6.0 * s.bb as f32 {
        // Un bote grande antes del flop viene casi siempre de una subida y una resubida.
        let others = (0..s.n).filter(|&q| q != p && snap.in_hand & bit(q) != 0 && s.can_act & bit(q) != 0).count();
        if others > 0 {
            return Some(Act::RaiseTo((to as f32 / 3.2).max(2.2 * s.bb as f32) as i32));
        }
    }
    Some(Act::RaiseTo(to))
}

/// Ajusta la acción a lo permitido: las lecturas y las suposiciones no siempre cuadran al céntimo.
fn legalize(s: &State, a: Act) -> Act {
    let l = s.legal();
    match a {
        Act::RaiseTo(x) => match l.raise {
            Some((lo, hi)) => Act::RaiseTo(x.clamp(lo, hi)),
            None if l.to_call > 0 => Act::Call,
            None => Act::Check,
        },
        Act::Call if l.to_call == 0 => Act::Check,
        Act::Check if l.to_call > 0 => Act::Call,
        a => a,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::game::{FLOP, TURN};
    use crate::rng::Rng;

    fn snap_of(s: &State) -> Snapshot {
        let n = s.n as usize;
        Snapshot {
            street: s.street,
            in_hand: s.in_hand,
            bets: s.bet[..n].to_vec(),
            before: (0..n).map(|p| Some(s.paid[p] - s.bet[p])).collect(),
            pot_before: None,
            to_act: Some(s.to_act),
        }
    }

    fn run(s: &State, acts: &[Act]) -> State {
        let mut t = s.clone();
        for &a in acts {
            t.try_apply(a).unwrap();
        }
        t
    }

    #[test]
    fn one_step_at_a_time_is_exact() {
        // Mirando la mesa después de cada acción se recupera la mano tal cual.
        let mut rng = Rng::new(4);
        for _ in 0..4000 {
            let n = 2 + rng.below(6) as usize;
            let stacks: Vec<i32> = (0..n).map(|_| 300 + rng.below(20_000) as i32).collect();
            let mut s = State::new(&stacks, rng.below(n as u32) as u8, 50, 100, 0, 0);
            let mut known = s.clone();
            while !s.over {
                let l = s.legal();
                let a = match (rng.below(8), l.raise) {
                    (0, _) if l.to_call > 0 => Act::Fold,
                    (1 | 2, Some((lo, hi))) => Act::RaiseTo((lo + rng.below(400) as i32).min(hi)),
                    _ if l.to_call > 0 => Act::Call,
                    _ => Act::Check,
                };
                s.apply(a);
                if s.over {
                    break;
                }
                let got = infer(&known, &snap_of(&s)).unwrap();
                known = run(&known, &got);
                assert_eq!((known.pot(), known.in_hand, known.to_act, known.street), (s.pot(), s.in_hand, s.to_act, s.street));
                assert_eq!(known.stack, s.stack);
            }
        }
    }

    #[test]
    fn jumps_from_the_start() {
        // Seis jugadores, flop, bote de 7 ciegas con dos dentro: subida a 2,75 y un pago desde la grande.
        let s = State::new(&[10_000; 6], 0, 50, 100, 0, 0);
        let snap = Snapshot {
            street: FLOP,
            in_hand: 0b000101,
            bets: vec![0, 0, 400, 0, 0, 0],
            before: vec![None; 6],
            pot_before: Some(700),
            to_act: Some(0),
        };
        let t = run(&s, &infer(&s, &snap).unwrap());
        assert_eq!((t.street, t.to_act, t.in_hand), (FLOP, 0, 0b101));
        assert_eq!(t.pot() - 400, 700 - 50 + 50);
        assert_eq!(t.to_call(0), 400);
    }

    #[test]
    fn big_preflop_pot_becomes_a_reraise() {
        let s = State::new(&[20_000; 4], 0, 50, 100, 0, 0);
        let snap = Snapshot { street: FLOP, in_hand: 0b1001, bets: vec![0; 4], before: vec![None; 4], pot_before: Some(2150), to_act: Some(3) };
        let got = infer(&s, &snap).unwrap();
        assert_eq!(got.iter().filter(|a| matches!(a, Act::RaiseTo(_))).count(), 2, "{got:?}");
        assert_eq!(run(&s, &got).pot(), 2150);
    }

    #[test]
    fn skipped_streets() {
        let s = State::new(&[10_000; 3], 2, 50, 100, 0, 0);
        let snap = Snapshot { street: TURN, in_hand: 0b101, bets: vec![0; 3], before: vec![None; 3], pot_before: Some(900), to_act: Some(0) };
        let t = run(&s, &infer(&s, &snap).unwrap());
        assert_eq!((t.street, t.in_hand, t.to_act), (TURN, 0b101, 0));
        assert!((t.pot() - 900).abs() <= 100);
    }

    #[test]
    fn silent_callers() {
        // Sube el primero, el siguiente sigue con cartas pero no se ve su apuesta, y le toca al botón.
        let s = State::new(&[10_000; 6], 5, 50, 100, 0, 0);
        let mut snap = Snapshot { street: PREFLOP, in_hand: 0b101111, bets: vec![50, 100, 300, 0, 0, 0], before: vec![None; 6], pot_before: None, to_act: Some(5) };
        let got = infer(&s, &snap).unwrap();
        assert_eq!(got, [Act::RaiseTo(300), Act::Call, Act::Fold]);
        assert_eq!(run(&s, &got).to_act, 5);
        // Si nadie pudiera dejarle el turno a quien se dice, hay que avisar en vez de inventar.
        snap.bets[5] = 700;
        assert!(infer(&s, &snap).is_err());
    }

    #[test]
    fn rejects_another_hand() {
        let mut s = State::new(&[1000; 2], 0, 50, 100, 0, 0);
        s.apply(Act::Call);
        s.apply(Act::Check);
        let snap = Snapshot { street: PREFLOP, in_hand: 3, bets: vec![50, 100], before: vec![None; 2], pot_before: None, to_act: Some(0) };
        assert!(infer(&s, &snap).is_err());
    }
}

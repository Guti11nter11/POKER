//! Reconstruye las acciones de una mano a partir de lo que se ve en la mesa.
//!
//! La pantalla de una app (o lo que cuenta el usuario) enseña fichas, apuestas y quién sigue
//! dentro, pero no el orden de lo ocurrido, y a veces falta o sobra algún dato. A partir de la
//! última situación conocida se busca la secuencia de acciones más natural que lleva hasta lo que
//! se ve ahora: cada lectura que haya que dar por mala y cada jugada rara tienen un coste, y gana
//! la explicación más barata. Cuanto más a menudo se mira la mesa, menos hay que suponer.

use crate::game::{bit, Act, State, MAXP, PREFLOP};

/// Lo que se ve de la mesa en un momento dado. Los asientos son los de `State`.
#[derive(Clone, Debug)]
pub struct Snapshot {
    pub street: u8,
    /// Siguen con cartas.
    pub in_hand: u16,
    /// No se ve bien si siguen o no.
    pub unsure: u16,
    /// Apostado en la ronda actual por cada jugador; 0 si no se ve ninguna apuesta.
    pub bets: Vec<i32>,
    /// Aportado en toda la mano por cada jugador, según las fichas que le quedan (`None` si no se sabe).
    pub paid: Vec<Option<i32>>,
    /// Bote total, con las apuestas de la ronda, si se sabe.
    pub pot: Option<i32>,
    /// Quién tiene el turno, si se sabe.
    pub to_act: Option<u8>,
    /// Lo que le cuesta seguir a quien tiene el turno, si se sabe.
    pub price: Option<i32>,
}

/// Lo que cuesta creerse cada cosa. Las cifras solo importan unas respecto a otras.
mod cost {
    /// Hay una apuesta que no se ve.
    pub const MISSED: f32 = 1.0;
    /// Se ve una cantidad y es otra.
    pub const WRONG: f32 = 3.0;
    /// La cantidad que se ve está redondeada.
    pub const ROUNDED: f32 = 0.05;
    /// Lo que cuesta seguir no es exactamente lo que dice el botón: antes falta una apuesta por ver.
    pub const PRICE_OFF: f32 = 1.3;
    /// La apuesta no se ve, pero las fichas que faltan la explican.
    pub const FROM_STACK: f32 = 0.1;
    /// Retirarse pudiendo pasar gratis.
    pub const ODD_FOLD: f32 = 0.4;
    /// Dar por retirado a quien no se ve si lo está.
    pub const UNSURE_FOLD: f32 = 0.3;
    /// Igualar primero para subir después.
    pub const SLOW_RAISE: f32 = 0.15;
    /// Suponer que sube alguien cuya apuesta no se ve.
    pub const HIDDEN_RAISE: f32 = 0.2;
    /// Cada acción de más.
    pub const STEP: f32 = 0.01;
}

/// Acciones que faltan para pasar de `state` a lo que muestra `snap` y cuánto hay que forzar las lecturas.
pub fn infer(state: &State, snap: &Snapshot) -> Result<(Vec<Act>, f32), String> {
    let mut s = state.clone();
    let mut out = Vec::new();
    if snap.street < s.street {
        // Con la ronda recién cerrada, la carta siguiente tarda un poco en salir: no hay nada nuevo.
        let just_closed = snap.street + 1 == s.street && s.bet == [0; MAXP] && s.acted == 0;
        return if just_closed && snap.to_act.is_none() {
            Ok((out, 0.0))
        } else {
            Err("la mesa muestra una ronda anterior a la conocida: es otra mano".into())
        };
    }
    if snap.to_act.is_some_and(|t| (snap.in_hand | snap.unsure) & bit(t) == 0) {
        return Err("tiene el turno alguien que no sigue en la mano".into());
    }
    let target = before_targets(&s, snap);
    for _ in 0..200 {
        if s.over || s.street == snap.street {
            break;
        }
        let act = legalize(&s, past_street(&s, snap, &target));
        s.apply(act);
        out.push(act);
    }
    if s.over {
        // Todos all-in: las cartas que faltan salen solas.
        let same = (s.in_hand ^ snap.in_hand) & !snap.unsure == 0;
        return if same || s.street < snap.street || snap.in_hand.count_ones() <= 1 {
            Ok((out, 0.0))
        } else {
            Err("la mano terminaría antes de llegar a lo que se ve".into())
        };
    }
    let (more, doubt) = Search::new(&s, snap).run(&s)?;
    out.extend(more);
    Ok((out, doubt))
}

/// Cuánto debía llevar puesto cada jugador al empezar la ronda que se ve.
fn before_targets(s: &State, snap: &Snapshot) -> Vec<i32> {
    let n = s.n as usize;
    let inside = |p: usize| (snap.in_hand | snap.unsure) & bit(p as u8) != 0;
    // Al empezar la ronda todos los que siguen habían puesto lo mismo, salvo quien fuera all-in. Si a
    // alguien le sale más es porque no se ve su apuesta de ahora, así que vale el más bajo.
    let known = |p: usize| snap.paid.get(p).copied().flatten().map(|v| (v - snap.bets[p]).clamp(s.paid[p], s.total(p as u8)));
    let level = (0..n).filter(|&p| inside(p) && known(p).is_some_and(|v| v < s.total(p as u8))).filter_map(known).min();
    let target: Vec<Option<i32>> = (0..n)
        .map(|p| match (known(p), inside(p)) {
            (Some(v), _) => Some(v.min(level.unwrap_or(i32::MAX)).max(s.paid[p])),
            (None, true) => level.map(|l| l.clamp(s.paid[p], s.total(p as u8))),
            (None, false) => Some(s.paid[p]),
        })
        .collect();
    // Lo que falta para llegar al bote se reparte a partes iguales entre los demás.
    let missing = target.iter().filter(|t| t.is_none()).count().max(1) as i32;
    let share = snap.pot.map(|pot| {
        let before = pot - snap.bets.iter().sum::<i32>();
        (before - target.iter().flatten().sum::<i32>()).max(0) / missing
    });
    (0..n).map(|p| target[p].or(share).unwrap_or(s.paid[p]).clamp(s.paid[p], s.total(p as u8))).collect()
}

/// Acción en una ronda que ya terminó: hay que igualar lo que se sabe que se puso.
fn past_street(s: &State, snap: &Snapshot, target: &[i32]) -> Act {
    let p = s.to_act;
    let i = p as usize;
    let tc = s.to_call(p);
    let last_chance = s.street + 1 == snap.street;
    let need = target[i] - s.paid[i];
    let stays = snap.in_hand | snap.unsure;
    if stays & bit(p) == 0 {
        // Lo que puso quien ya no está: si es menos que los demás, apostó y se fue ante una subida.
        let most = (0..s.n).filter(|&q| stays & bit(q) != 0).map(|q| target[q as usize] - s.paid[q as usize]).max();
        if need > tc && most.is_some_and(|m| m > need) {
            return Act::RaiseTo(s.bet[i] + need);
        }
        if need >= tc && need > 0 {
            return if tc > 0 { Act::Call } else { Act::Check };
        }
        // Se retira al afrontar una apuesta o, como tarde, en la última ronda pasada.
        return if tc > 0 || last_chance { Act::Fold } else { Act::Check };
    }
    if tc > 0 && snap.unsure & bit(p) != 0 {
        // No se ve bien si sigue y sus propias fichas dicen que no puso lo que costaba seguir: se retiró.
        // Las fichas solo pueden exagerar lo puesto (si no se ve su apuesta de ahora), nunca quedarse cortas.
        let own = snap.paid.get(i).copied().flatten().map(|v| v - snap.bets[i]);
        let price = s.paid[i] + tc;
        if own.is_some_and(|v| v < price && gap(v, price).is_none()) {
            return Act::Fold;
        }
    }
    if need <= tc {
        return if tc > 0 { Act::Call } else { Act::Check };
    }
    let to = s.bet[i] + need;
    if s.street == PREFLOP && s.raises == 0 && to as f32 > 6.0 * s.bb as f32 {
        // Un bote grande antes del flop viene casi siempre de una subida y una resubida.
        let others = (0..s.n).filter(|&q| q != p && stays & bit(q) != 0 && s.can_act & bit(q) != 0).count();
        if others > 0 {
            return Act::RaiseTo((to as f32 / 3.2).max(2.2 * s.bb as f32) as i32);
        }
    }
    Act::RaiseTo(to)
}

/// Las cantidades en pantalla vienen redondeadas («1,2K»): se admite un 2 % de diferencia, aunque
/// si algo cuadra al céntimo se prefiere.
fn gap(a: i32, b: i32) -> Option<f32> {
    match (a - b).abs() {
        0 => Some(0.0),
        d if d <= a.max(b) / 50 => Some(cost::ROUNDED),
        _ => None,
    }
}

/// Búsqueda de la explicación más barata para lo que se ve en la ronda actual.
struct Search<'a> {
    snap: &'a Snapshot,
    /// Apostado en la ronda por cada uno según sus fichas, si se ven.
    by_stack: [Option<i32>; MAXP],
    /// Cantidades a las que alguien ha podido subir.
    levels: Vec<i32>,
    path: Vec<Act>,
    best: Option<(f32, Vec<Act>)>,
    limit: f32,
    nodes: u32,
}

impl<'a> Search<'a> {
    fn new(s: &State, snap: &'a Snapshot) -> Search<'a> {
        let n = s.n as usize;
        let mut by_stack = [None; MAXP];
        for p in 0..n {
            by_stack[p] = snap.paid.get(p).copied().flatten().map(|v| (v - (s.paid[p] - s.bet[p])).max(0));
        }
        let mut levels: Vec<i32> = snap.bets.iter().copied().chain(by_stack.iter().flatten().copied()).collect();
        if let (Some(t), Some(price)) = (snap.to_act, snap.price) {
            levels.push(s.bet[t as usize].max(snap.bets[t as usize]) + price);
        }
        levels.sort_unstable();
        levels.dedup();
        Search { snap, by_stack, levels, path: Vec::new(), best: None, limit: 0.0, nodes: 0 }
    }

    fn run(mut self, s: &State) -> Result<(Vec<Act>, f32), String> {
        // Primero lo que cuadra del todo y, si no hay nada, se van admitiendo lecturas malas.
        for limit in [0.7, 1.7, 3.5, 8.0] {
            (self.limit, self.nodes) = (limit, 0);
            self.explore(s, &s.bet, 0.0);
            if let Some((doubt, acts)) = self.best.take() {
                return Ok((acts, doubt));
            }
        }
        Err("lo que se ve no cuadra con ninguna forma de jugar la mano".into())
    }

    /// `bets` son las apuestas de la ronda, también cuando la última acción la acaba de cerrar.
    fn explore(&mut self, s: &State, bets: &[i32; MAXP], spent: f32) {
        self.nodes += 1;
        if self.nodes > 40_000 || spent + self.misread(s, bets, true) >= self.limit {
            return;
        }
        if let Some(price) = self.end(s) {
            let total = spent + price + self.misread(s, bets, false);
            if total < self.limit {
                self.limit = total;
                self.best = Some((total, self.path.clone()));
            }
        }
        if s.over || s.street != self.snap.street {
            return;
        }
        for (act, extra) in self.moves(s) {
            let mut t = s.clone();
            let act = legalize(s, act);
            t.apply(act);
            let mut after = s.bet;
            let p = s.to_act as usize;
            after[p] += t.paid[p] - s.paid[p];
            self.path.push(act);
            self.explore(&t, &after, spent + extra + cost::STEP);
            self.path.pop();
        }
    }

    /// ¿Puede ser esta la situación que se ve? Si puede, devuelve lo que cuesta creerse el precio.
    fn end(&self, s: &State) -> Option<f32> {
        if (s.in_hand ^ self.snap.in_hand) & !self.snap.unsure != 0 {
            return None;
        }
        let Some(t) = self.snap.to_act else { return Some(0.0) };
        if s.over || s.street != self.snap.street || s.to_act != t {
            return None;
        }
        let price = s.legal().to_call;
        match self.snap.price {
            Some(x) if x != price => gap(price, x).map(|_| cost::PRICE_OFF),
            _ => Some(0.0),
        }
    }

    /// Coste de las lecturas que no casan con esas apuestas. Con `settled`, solo las que ya no tienen
    /// arreglo: en una ronda las apuestas únicamente crecen.
    fn misread(&self, s: &State, bets: &[i32; MAXP], settled: bool) -> f32 {
        (0..s.n as usize)
            .map(|p| {
                let (bet, seen) = (bets[p], self.snap.bets[p]);
                let stack = self.by_stack[p];
                if settled && bet <= seen.max(stack.unwrap_or(0)) {
                    return 0.0;
                }
                let by_stack = stack.and_then(|x| gap(bet, x)).map(|g| g + cost::FROM_STACK);
                match (gap(bet, seen), by_stack) {
                    (Some(a), Some(b)) => a.min(b),
                    // No se ve ninguna apuesta, pero a sus fichas les falta algo.
                    (Some(_), None) if seen == 0 && stack.is_some() => cost::MISSED,
                    (Some(g), None) | (None, Some(g)) => g,
                    (None, None) if seen == 0 => cost::MISSED,
                    (None, None) => cost::WRONG,
                }
            })
            .sum()
    }

    /// Qué ha podido hacer quien tiene el turno, de lo más a lo menos natural.
    fn moves(&self, s: &State) -> Vec<(Act, f32)> {
        let p = s.to_act;
        let i = p as usize;
        let tc = s.to_call(p);
        // Lo que ha puesto, por la apuesta que se ve o por las fichas que le faltan. Si no coinciden,
        // una de las dos está mal leída y se prueban ambas.
        let own = [Some(self.snap.bets[i]), self.by_stack[i]].into_iter().flatten().filter(|&x| x > s.cur_bet);
        let raised = own.clone().next().is_some();
        let level = [Some(self.snap.bets[i]), self.by_stack[i]].into_iter().flatten().any(|x| gap(x, s.cur_bet).is_some());
        let gone = (self.snap.in_hand | self.snap.unsure) & bit(p) == 0;
        let mut out: Vec<(Act, f32)> = own.map(|x| (Act::RaiseTo(x), 0.0)).collect();
        out.dedup();
        if !gone || tc == 0 || level {
            out.push((if tc > 0 { Act::Call } else { Act::Check }, if raised && !level { cost::SLOW_RAISE } else { 0.0 }));
        }
        if gone {
            out.push((Act::Fold, if tc > 0 { 0.0 } else { cost::ODD_FOLD }));
        } else {
            if let (false, Some((least, most))) = (raised, s.legal().raise) {
                // Puede que nadie enseñe la cantidad de esa subida: la mínima, o a medio camino de otra
                // que sí se ve y que tiene que caber después.
                let seen = self.levels.iter().copied().filter(|&x| x > s.cur_bet);
                let guessed = seen.clone().map(|x| (s.cur_bet + x) / 2).chain([least]);
                let sizes = seen.chain(guessed).filter(|x| (least..=most).contains(x));
                out.extend(sizes.map(|x| (Act::RaiseTo(x), cost::HIDDEN_RAISE)));
            }
            if self.snap.unsure & bit(p) != 0 {
                out.push((Act::Fold, cost::UNSURE_FOLD + if tc > 0 { 0.0 } else { cost::ODD_FOLD }));
            }
        }
        out
    }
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
            unsure: 0,
            bets: s.bet[..n].to_vec(),
            paid: s.paid[..n].iter().map(|&x| Some(x)).collect(),
            pot: None,
            to_act: Some(s.to_act),
            price: Some(s.legal().to_call),
        }
    }

    /// Una foto en la que solo se ven las apuestas y, quizá, el bote.
    fn plain(street: u8, in_hand: u16, bets: &[i32], pot: Option<i32>, to_act: u8) -> Snapshot {
        let paid = vec![None; bets.len()];
        Snapshot { street, in_hand, unsure: 0, bets: bets.to_vec(), paid, pot, to_act: Some(to_act), price: None }
    }

    fn random_act(s: &State, rng: &mut Rng) -> Act {
        let l = s.legal();
        match (rng.below(8), l.raise) {
            (0, _) if l.to_call > 0 => Act::Fold,
            (1 | 2, Some((lo, hi))) => Act::RaiseTo((lo + rng.below(400) as i32).min(hi)),
            _ if l.to_call > 0 => Act::Call,
            _ => Act::Check,
        }
    }

    fn random_hand(rng: &mut Rng, most: u32) -> State {
        let n = 2 + rng.below(most - 1) as usize;
        let stacks: Vec<i32> = (0..n).map(|_| 300 + rng.below(20_000) as i32).collect();
        State::new(&stacks, rng.below(n as u32) as u8, 50, 100, 0, 0)
    }

    fn run(s: &State, acts: &[Act]) -> State {
        let mut t = s.clone();
        for &a in acts {
            t.try_apply(a).unwrap();
        }
        t
    }

    fn same(a: &State, b: &State) {
        assert_eq!((a.pot(), a.in_hand, a.to_act, a.street, a.stack), (b.pot(), b.in_hand, b.to_act, b.street, b.stack));
    }

    #[test]
    fn one_step_at_a_time_is_exact() {
        // Mirando la mesa después de cada acción se recupera la mano tal cual.
        let mut rng = Rng::new(4);
        for _ in 0..4000 {
            let mut s = random_hand(&mut rng, 7);
            let mut known = s.clone();
            while !s.over {
                let a = random_act(&s, &mut rng);
                s.apply(a);
                if !s.over {
                    let (got, doubt) = infer(&known, &snap_of(&s)).unwrap();
                    known = run(&known, &got);
                    same(&known, &s);
                    assert!(doubt < 0.5, "{doubt}");
                }
            }
        }
    }

    #[test]
    fn folds_show_in_the_chips_when_no_cards_are_seen() {
        // Una mesa en la que no se ven las cartas de nadie (todos «no se sabe»), pero sí las fichas, las
        // apuestas y la barra del turno. Quien se retira, también si con eso cierra la ronda, no puso lo que
        // costaba seguir: no hay que hacerle pagar. Solo se confunde, dentro del redondeo de las cantidades,
        // con quien paga con las pocas fichas que le quedan.
        let mut rng = Rng::new(33);
        let (mut looks, mut wrong) = (0, 0);
        for _ in 0..3000 {
            let mut s = random_hand(&mut rng, 9);
            let mut known = s.clone();
            while !s.over {
                let a = random_act(&s, &mut rng);
                s.apply(a);
                if !s.over {
                    let mut snap = snap_of(&s);
                    snap.unsure = (1u16 << s.n) - 1;
                    snap.in_hand = 0;
                    let (got, _) = infer(&known, &snap).unwrap();
                    known = run(&known, &got);
                    looks += 1;
                    if (known.pot(), known.in_hand, known.to_act, known.street) != (s.pot(), s.in_hand, s.to_act, s.street) {
                        wrong += 1;
                        known = s.clone();
                    }
                }
            }
        }
        eprintln!("mal {wrong} de {looks}");
        assert!(wrong * 1000 < looks, "mal {wrong} de {looks}");
    }

    #[test]
    fn looking_only_on_my_turn_is_exact() {
        // Si se ven las fichas de todos, basta con mirar cuando toca jugar, aunque no se vea ninguna apuesta.
        let mut rng = Rng::new(9);
        for hand in 0..4000 {
            let mut s = random_hand(&mut rng, 9);
            let mut known = s.clone();
            while !s.over {
                let a = random_act(&s, &mut rng);
                if s.to_act == 0 {
                    let mut snap = snap_of(&s);
                    if hand % 2 == 0 {
                        snap.bets.fill(0);
                    }
                    let (got, _) = infer(&known, &snap).unwrap();
                    known = run(&known, &got);
                    same(&known, &s);
                    known.apply(a);
                }
                s.apply(a);
            }
        }
    }

    #[test]
    fn the_price_is_right_even_with_missing_bets() {
        // Faltan apuestas, fichas y saber si alguien se ha ido, pero el botón dice lo que cuesta pagar.
        let mut rng = Rng::new(21);
        let (mut turns, mut exact, mut unexplained) = (0, 0, 0);
        for _ in 0..3000 {
            let mut s = random_hand(&mut rng, 9);
            let mut known = s.clone();
            while !s.over {
                let a = random_act(&s, &mut rng);
                if s.to_act == 0 {
                    let mut snap = snap_of(&s);
                    for p in 1..s.n as usize {
                        if rng.below(4) == 0 {
                            snap.bets[p] = 0;
                        }
                        if rng.below(2) == 0 {
                            snap.paid[p] = None;
                        }
                        if rng.below(10) == 0 {
                            snap.unsure |= bit(p as u8);
                        }
                    }
                    let Ok((got, _)) = infer(&known, &snap) else {
                        unexplained += 1;
                        known = s.clone();
                        known.apply(a);
                        s.apply(a);
                        continue;
                    };
                    known = run(&known, &got);
                    assert_eq!((known.to_act, known.street, known.legal().to_call), (0, s.street, s.legal().to_call));
                    turns += 1;
                    exact += (known.pot() == s.pot() && known.in_hand == s.in_hand) as u32;
                    // Las diferencias no deben acumularse: a partir de aquí se sigue con la mano real.
                    known = s.clone();
                    known.apply(a);
                }
                s.apply(a);
            }
        }
        assert!(exact * 100 > turns * 90 && unexplained * 1000 < turns, "{exact} exactas y {unexplained} sin explicar de {turns}");
    }

    #[test]
    fn jumps_from_the_start() {
        // Seis jugadores, flop, bote de 7 ciegas con dos dentro: subida a 2,75 y un pago desde la grande.
        let s = State::new(&[10_000; 6], 0, 50, 100, 0, 0);
        let snap = plain(FLOP, 0b000101, &[0, 0, 400, 0, 0, 0], Some(1100), 0);
        let t = run(&s, &infer(&s, &snap).unwrap().0);
        assert_eq!((t.street, t.to_act, t.in_hand), (FLOP, 0, 0b101));
        assert_eq!(t.pot() - 400, 700 - 50 + 50);
        assert_eq!(t.to_call(0), 400);
    }

    #[test]
    fn big_preflop_pot_becomes_a_reraise() {
        let s = State::new(&[20_000; 4], 0, 50, 100, 0, 0);
        let (got, _) = infer(&s, &plain(FLOP, 0b1001, &[0; 4], Some(2150), 3)).unwrap();
        assert_eq!(got.iter().filter(|a| matches!(a, Act::RaiseTo(_))).count(), 2, "{got:?}");
        assert_eq!(run(&s, &got).pot(), 2150);
    }

    #[test]
    fn skipped_streets() {
        let s = State::new(&[10_000; 3], 2, 50, 100, 0, 0);
        let t = run(&s, &infer(&s, &plain(TURN, 0b101, &[0; 3], Some(900), 0)).unwrap().0);
        assert_eq!((t.street, t.in_hand, t.to_act), (TURN, 0b101, 0));
        assert!((t.pot() - 900).abs() <= 100);
    }

    #[test]
    fn hidden_bets() {
        // Sube el primero, el siguiente sigue con cartas pero no se ve su apuesta, y le toca al botón.
        let s = State::new(&[10_000; 6], 5, 50, 100, 0, 0);
        let snap = plain(PREFLOP, 0b101111, &[50, 100, 300, 0, 0, 0], None, 5);
        assert_eq!(infer(&s, &snap).unwrap().0, [Act::RaiseTo(300), Act::Call, Act::Fold]);
        // Pagar cuesta 900 y nadie enseña esa apuesta: la hizo alguien de quien no se ve ninguna.
        let snap = Snapshot { price: Some(900), ..snap };
        assert_eq!(infer(&s, &snap).unwrap().0, [Act::RaiseTo(300), Act::RaiseTo(900), Act::Fold]);
    }

    #[test]
    fn limps_before_a_raise() {
        // Entra uno, pago yo, sube el botón y paga el que entró: vuelve a tocarme con mi ciega puesta.
        let s = State::new(&[10_000; 6], 2, 50, 100, 0, 0);
        let mut snap = plain(PREFLOP, 0b100111, &[100, 100, 650, 50, 100, 650], None, 0);
        let want = [Act::Call, Act::Call, Act::Call, Act::RaiseTo(650), Act::Fold, Act::Fold, Act::Call];
        assert_eq!(infer(&s, &snap).unwrap().0, want);
        // Lo mismo sin ver la apuesta del botón.
        (snap.bets[2], snap.price) = (0, Some(550));
        assert_eq!(infer(&s, &snap).unwrap().0, want);
    }

    #[test]
    fn waits_for_the_next_card() {
        // Se cierra la ronda y la carta aún no ha salido: ni es otra mano ni hay nada que añadir.
        let mut s = State::new(&[1000; 2], 0, 50, 100, 0, 0);
        let snap = Snapshot { to_act: None, ..plain(PREFLOP, 3, &[100, 100], None, 0) };
        let (got, _) = infer(&s, &snap).unwrap();
        assert_eq!(got, [Act::Call]);
        s = run(&s, &[Act::Call, Act::Check]);
        assert_eq!(infer(&s, &snap).unwrap().0, []);
        assert!(infer(&s, &plain(PREFLOP, 3, &[50, 100], None, 0)).is_err());
    }

    #[test]
    fn refuses_the_impossible() {
        let s = State::new(&[10_000; 3], 0, 50, 100, 0, 0);
        // El turno es de alguien sin cartas, o se paga un precio que nadie ha podido poner.
        assert!(infer(&s, &plain(PREFLOP, 0b110, &[0, 50, 100], None, 0)).is_err());
        let alone = Snapshot { price: Some(900), ..plain(PREFLOP, 0b001, &[0, 50, 100], None, 0) };
        assert!(infer(&s, &alone).is_err());
    }
}

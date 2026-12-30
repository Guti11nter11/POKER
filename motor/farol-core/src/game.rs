//! Reglas de Texas Hold'em sin límite para 2 a 10 jugadores.
//!
//! `State` es pequeño y barato de copiar porque el entrenamiento y la búsqueda lo
//! clonan millones de veces. No conoce las cartas: solo apuestas, turnos y botes.
//! Los asientos son consecutivos (0..n) y solo cuentan los jugadores con cartas.

pub const MAXP: usize = 10;
pub const NOBODY: u8 = 255;

pub const PREFLOP: u8 = 0;
pub const FLOP: u8 = 1;
pub const TURN: u8 = 2;
pub const RIVER: u8 = 3;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Act {
    Fold,
    Check,
    Call,
    /// Apostar o subir hasta este total en la ronda.
    RaiseTo(i32),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Legal {
    /// Lo que falta por poner para seguir (0 = se puede pasar). Ya recortado a la ficha disponible.
    pub to_call: i32,
    /// Rango de subida permitido, como total de la ronda. `None` si no se puede subir.
    pub raise: Option<(i32, i32)>,
}

#[derive(Clone, Debug)]
pub struct State {
    pub n: u8,
    pub button: u8,
    pub street: u8,
    pub to_act: u8,
    /// La mano ha terminado (todos retirados menos uno, o hay que enseñar cartas).
    pub over: bool,
    pub bb: i32,
    /// Fichas por delante.
    pub stack: [i32; MAXP],
    /// Apostado en la ronda actual.
    pub bet: [i32; MAXP],
    /// Aportado al bote en toda la mano.
    pub paid: [i32; MAXP],
    /// Siguen en la mano.
    pub in_hand: u16,
    /// Siguen en la mano y les quedan fichas.
    pub can_act: u16,
    /// Han hablado desde la última subida completa.
    pub acted: u16,
    /// Apuesta más alta de la ronda.
    pub cur_bet: i32,
    /// Incremento mínimo de la próxima subida.
    pub min_inc: i32,
    /// Apuesta que había cuando cada jugador habló por última vez en la ronda.
    seen: [i32; MAXP],

    // Memoria resumida de la mano, que usa la abstracción de la estrategia.
    /// Subidas en la ronda (las ciegas no cuentan).
    pub raises: u8,
    /// Jugadores que han igualado desde la última subida (o entrado sin subir).
    pub callers: u8,
    /// Último agresor de la ronda.
    pub aggressor: u8,
    /// Primer jugador que subió preflop y cuántos quedaban por hablar detrás de él.
    pub opener: u8,
    pub opener_behind: u8,
    /// Último agresor de las rondas anteriores.
    pub initiative: u8,
    /// La ronda postflop anterior se pasó entera sin apuestas.
    pub prev_checked: bool,
    /// Acciones agresivas de cada jugador en la mano.
    pub aggr: [u8; MAXP],
    /// Han entrado voluntariamente en el bote preflop.
    pub voluntary: u16,
}

#[inline(always)]
pub const fn bit(p: u8) -> u16 {
    1 << p
}

impl State {
    /// Empieza una mano: pone antes y ciegas. `ante` lo paga cada jugador; `bb_ante`, solo la ciega grande.
    pub fn new(stacks: &[i32], button: u8, sb: i32, bb: i32, ante: i32, bb_ante: i32) -> State {
        let n = stacks.len();
        assert!((2..=MAXP).contains(&n), "la mesa admite de 2 a {MAXP} jugadores");
        assert!(stacks.iter().all(|&s| s > 0), "todos los jugadores necesitan fichas");
        assert!((button as usize) < n && bb > 0 && sb >= 0 && ante >= 0 && bb_ante >= 0);
        let mut s = State {
            n: n as u8,
            button,
            street: PREFLOP,
            to_act: 0,
            over: false,
            bb,
            stack: [0; MAXP],
            bet: [0; MAXP],
            paid: [0; MAXP],
            in_hand: (1u16 << n) - 1,
            can_act: (1u16 << n) - 1,
            acted: 0,
            cur_bet: bb,
            min_inc: bb,
            seen: [0; MAXP],
            raises: 0,
            callers: 0,
            aggressor: NOBODY,
            opener: NOBODY,
            opener_behind: 0,
            initiative: NOBODY,
            prev_checked: false,
            aggr: [0; MAXP],
            voluntary: 0,
        };
        s.stack[..n].copy_from_slice(stacks);
        let (sbp, bbp) = (s.sb_seat(), s.bb_seat());
        for p in 0..n as u8 {
            // El ante es dinero muerto: va al bote, no a la apuesta de la ronda.
            let a = ante + if p == bbp { bb_ante } else { 0 };
            let a = a.min(s.stack[p as usize]);
            s.stack[p as usize] -= a;
            s.paid[p as usize] += a;
        }
        s.put(sbp, sb);
        s.put(bbp, bb);
        for p in 0..n as u8 {
            if s.stack[p as usize] == 0 {
                s.can_act &= !bit(p);
            }
        }
        s.to_act = bbp;
        s.advance();
        s
    }

    fn put(&mut self, p: u8, amount: i32) {
        let p = p as usize;
        let a = amount.min(self.stack[p]);
        self.stack[p] -= a;
        self.bet[p] += a;
        self.paid[p] += a;
    }

    #[inline]
    pub fn next_seat(&self, p: u8) -> u8 {
        if p + 1 == self.n {
            0
        } else {
            p + 1
        }
    }

    /// Con dos jugadores, el botón es la ciega pequeña.
    pub fn sb_seat(&self) -> u8 {
        if self.n == 2 {
            self.button
        } else {
            self.next_seat(self.button)
        }
    }

    pub fn bb_seat(&self) -> u8 {
        self.next_seat(self.sb_seat())
    }

    #[inline]
    pub fn pot(&self) -> i32 {
        self.paid[..self.n as usize].iter().sum()
    }

    #[inline]
    pub fn is_in(&self, p: u8) -> bool {
        self.in_hand & bit(p) != 0
    }

    /// Queda más de un jugador: hay que enseñar cartas.
    pub fn showdown(&self) -> bool {
        self.over && self.in_hand.count_ones() > 1
    }

    /// Orden en que habla postflop: 0 es el primero después del botón.
    #[inline]
    pub fn post_order(&self, p: u8) -> u8 {
        (p + self.n - self.button - 1) % self.n
    }

    #[inline]
    pub fn to_call(&self, p: u8) -> i32 {
        (self.cur_bet - self.bet[p as usize]).max(0).min(self.stack[p as usize])
    }

    /// Fichas con las que empezó la mano.
    #[inline]
    pub fn total(&self, p: u8) -> i32 {
        self.stack[p as usize] + self.paid[p as usize]
    }

    /// Opciones del jugador que tiene el turno.
    #[inline]
    pub fn legal(&self) -> Legal {
        let p = self.to_act;
        let i = p as usize;
        let to_call = self.to_call(p);
        let max_to = self.bet[i] + self.stack[i];
        // Un all-in que no llega a subida completa no reabre las apuestas a quien ya habló.
        let reopened = self.acted & bit(p) == 0 || self.cur_bet - self.seen[i] >= self.min_inc;
        let someone_else = self.can_act & !bit(p) != 0;
        let raise = if max_to > self.cur_bet && reopened && someone_else {
            Some(((self.cur_bet + self.min_inc).min(max_to), max_to))
        } else {
            None
        };
        Legal { to_call, raise }
    }

    /// Comprueba y aplica. Para datos externos (interfaz, lectura de pantalla).
    pub fn try_apply(&mut self, a: Act) -> Result<(), String> {
        if self.over {
            return Err("la mano ya ha terminado".into());
        }
        let l = self.legal();
        match a {
            Act::Fold => {}
            Act::Check if l.to_call > 0 => return Err(format!("no puede pasar: hay {} por igualar", l.to_call)),
            Act::Call if l.to_call == 0 => return Err("no hay nada que igualar".into()),
            Act::RaiseTo(x) => match l.raise {
                None => return Err("no se puede subir".into()),
                Some((lo, hi)) if x < lo || x > hi => {
                    return Err(format!("la subida debe estar entre {lo} y {hi}, y es {x}"))
                }
                _ => {}
            },
            _ => {}
        }
        self.apply(a);
        Ok(())
    }

    /// Aplica una acción legal del jugador que tiene el turno.
    pub fn apply(&mut self, a: Act) {
        let p = self.to_act;
        let i = p as usize;
        match a {
            Act::Fold => {
                self.in_hand &= !bit(p);
                self.can_act &= !bit(p);
            }
            Act::Check => {}
            Act::Call => {
                let c = self.to_call(p);
                self.put(p, c);
                self.callers += 1;
                if self.street == PREFLOP {
                    self.voluntary |= bit(p);
                }
            }
            Act::RaiseTo(x) => {
                let inc = x - self.cur_bet;
                debug_assert!(inc > 0 && x - self.bet[i] <= self.stack[i], "subida ilegal {x} en {self:?}");
                self.put(p, x - self.bet[i]);
                if inc >= self.min_inc {
                    self.min_inc = inc;
                    self.acted = 0;
                }
                self.cur_bet = x;
                self.callers = 0;
                self.aggr[i] = self.aggr[i].saturating_add(1);
                if self.street == PREFLOP {
                    self.voluntary |= bit(p);
                    if self.opener == NOBODY {
                        self.opener = p;
                        self.opener_behind = self.behind(p);
                    }
                }
                self.aggressor = p;
                self.raises = self.raises.saturating_add(1);
            }
        }
        self.acted |= bit(p);
        self.seen[i] = self.cur_bet;
        if self.stack[i] == 0 {
            self.can_act &= !bit(p);
        }
        self.advance();
    }

    /// Jugadores que aún no han hablado desde la última subida completa, sin contar a `p`.
    #[inline]
    pub fn behind(&self, p: u8) -> u8 {
        (self.can_act & !self.acted & !bit(p)).count_ones() as u8
    }

    fn needs_action(&self, p: u8) -> bool {
        if self.can_act & bit(p) == 0 {
            return false;
        }
        if self.bet[p as usize] < self.cur_bet {
            return true;
        }
        // Sin nada que igualar, solo habla quien no lo ha hecho y tiene a alguien que pueda responderle.
        self.acted & bit(p) == 0 && self.can_act & !bit(p) != 0
    }

    fn advance(&mut self) {
        if self.in_hand.count_ones() <= 1 {
            self.over = true;
            return;
        }
        let mut p = self.to_act;
        for _ in 0..self.n {
            p = self.next_seat(p);
            if self.needs_action(p) {
                self.to_act = p;
                return;
            }
        }
        self.next_street();
    }

    fn next_street(&mut self) {
        if self.aggressor != NOBODY {
            self.initiative = self.aggressor;
        }
        self.prev_checked = self.street != PREFLOP && self.aggressor == NOBODY;
        if self.street == RIVER || self.can_act.count_ones() <= 1 {
            self.over = true;
            return;
        }
        self.street += 1;
        self.bet = [0; MAXP];
        self.seen = [0; MAXP];
        self.cur_bet = 0;
        self.min_inc = self.bb;
        self.acted = 0;
        self.raises = 0;
        self.callers = 0;
        self.aggressor = NOBODY;
        self.to_act = self.button;
        self.advance();
    }

    /// Reparte el bote. `rank[p]` es el valor de la mano de cada jugador (solo importa si sigue dentro).
    /// Devuelve lo que cobra cada uno, incluida la parte de su apuesta que nadie igualó.
    pub fn payouts(&self, rank: &[u16; MAXP]) -> [i32; MAXP] {
        let n = self.n as usize;
        let mut won = [0i32; MAXP];
        if self.in_hand.count_ones() == 1 {
            won[self.in_hand.trailing_zeros() as usize] = self.pot();
            return won;
        }
        let mut done = 0;
        loop {
            // Siguiente nivel de bote: la menor aportación pendiente entre quienes siguen dentro.
            let level = (0..n)
                .filter(|&p| self.is_in(p as u8) && self.paid[p] > done)
                .map(|p| self.paid[p])
                .min();
            let Some(level) = level else { break };
            let last = !(0..n).any(|p| self.is_in(p as u8) && self.paid[p] > level);
            let cap = if last { i32::MAX } else { level };
            let pot: i32 = (0..n).map(|p| (self.paid[p].min(cap) - done).max(0)).sum();
            let eligible = |p: usize| self.is_in(p as u8) && self.paid[p] >= level;
            let best = (0..n).filter(|&p| eligible(p)).map(|p| rank[p]).max().unwrap_or(0);
            let winners = (0..n).filter(|&p| eligible(p) && rank[p] == best).count() as i32;
            let (share, mut odd) = (pot / winners, pot % winners);
            // Las fichas sueltas van a los ganadores más cercanos al botón por su izquierda.
            let mut p = self.button;
            for _ in 0..n {
                p = self.next_seat(p);
                let i = p as usize;
                if eligible(i) && rank[i] == best {
                    won[i] += share + (odd > 0) as i32;
                    odd -= (odd > 0) as i32;
                }
            }
            done = level;
        }
        won
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rng::Rng;

    fn acts(s: &mut State, list: &[Act]) {
        for &a in list {
            s.try_apply(a).unwrap_or_else(|e| panic!("{a:?}: {e}"));
        }
    }

    #[test]
    fn heads_up_order_and_blinds() {
        let mut s = State::new(&[200, 200], 0, 1, 2, 0, 0);
        assert_eq!((s.sb_seat(), s.bb_seat(), s.to_act), (0, 1, 0));
        assert_eq!(s.legal(), Legal { to_call: 1, raise: Some((4, 200)) });
        acts(&mut s, &[Act::Call]);
        assert_eq!((s.street, s.to_act), (PREFLOP, 1), "la ciega grande conserva su opción");
        acts(&mut s, &[Act::Check]);
        assert_eq!((s.street, s.to_act, s.pot()), (FLOP, 1, 4), "postflop habla primero quien no es botón");
    }

    #[test]
    fn min_raise_and_reopen() {
        // Botón 0, ciegas 1 y 2, habla el 3.
        let mut s = State::new(&[1000, 1000, 1000, 1000], 0, 5, 10, 0, 0);
        assert_eq!(s.to_act, 3);
        acts(&mut s, &[Act::RaiseTo(30)]);
        assert_eq!(s.legal().raise, Some((50, 1000)), "la subida mínima repite el último incremento");
        assert!(s.clone().try_apply(Act::RaiseTo(45)).is_err());
        acts(&mut s, &[Act::RaiseTo(90)]);
        assert_eq!(s.legal().raise, Some((150, 1000)));
    }

    #[test]
    fn short_all_in_does_not_reopen() {
        let mut s = State::new(&[1000, 1000, 45, 1000], 0, 5, 10, 0, 0);
        // El 3 sube a 30, el botón paga, la pequeña se retira y la grande va all-in con 45 (no llega a 50).
        acts(&mut s, &[Act::RaiseTo(30), Act::Call, Act::Fold, Act::RaiseTo(45)]);
        assert_eq!(s.to_act, 3);
        assert_eq!(s.legal(), Legal { to_call: 15, raise: None });
        acts(&mut s, &[Act::Call, Act::Call]);
        assert_eq!((s.street, s.pot()), (FLOP, 45 * 3 + 5));
    }

    #[test]
    fn several_short_all_ins_do_reopen() {
        let mut s = State::new(&[1000, 45, 60, 1000, 1000], 0, 5, 10, 0, 0);
        // El 3 sube a 30; el 4 y el botón pagan; las ciegas van all-in con 45 y con 60: juntas suman una subida completa.
        acts(&mut s, &[Act::RaiseTo(30), Act::Call, Act::Call, Act::RaiseTo(45), Act::RaiseTo(60)]);
        assert_eq!(s.to_act, 3);
        assert!(s.legal().raise.is_some());
    }

    #[test]
    fn side_pots() {
        let mut s = State::new(&[50, 100, 200, 200], 3, 5, 10, 0, 0);
        // Botón 3; ciegas 0 y 1; habla el 2. Todos dentro.
        acts(&mut s, &[Act::RaiseTo(200), Act::Call, Act::Call, Act::Call]);
        assert!(s.showdown());
        let mut r = [0u16; MAXP];
        r[..4].copy_from_slice(&[9, 8, 7, 6]);
        let w = s.payouts(&r);
        // Principal 200 para el 0; primer lateral 150 para el 1; segundo lateral 200 para el 2.
        assert_eq!(&w[..4], &[200, 150, 200, 0]);
        r[..4].copy_from_slice(&[5, 5, 9, 9]);
        assert_eq!(&s.payouts(&r)[..4], &[0, 0, 275, 275]);
    }

    #[test]
    fn uncalled_bet_returns() {
        let mut s = State::new(&[500, 60], 0, 5, 10, 0, 0);
        acts(&mut s, &[Act::RaiseTo(500), Act::Call]);
        assert!(s.showdown());
        let mut r = [0u16; MAXP];
        r[1] = 5;
        assert_eq!(&s.payouts(&r)[..2], &[440, 120]);
    }

    #[test]
    fn odd_chip_goes_left_of_button() {
        let mut s = State::new(&[100, 100, 100], 0, 5, 10, 1, 0);
        acts(&mut s, &[Act::RaiseTo(20), Act::Call, Act::Call]);
        for _ in 0..3 {
            acts(&mut s, &[Act::Check, Act::Check, Act::Check]);
        }
        assert!(s.showdown());
        let mut r = [3u16; MAXP];
        r[0] = 9;
        r[2] = 9;
        let w = s.payouts(&r);
        assert_eq!((w[0] + w[2], w[2] - w[0]), (63, 1));
    }

    #[test]
    fn blind_all_in_edge_cases() {
        // La grande no cubre su ciega: la pequeña tiene que igualar lo que hay en juego (10), no lo puesto.
        let s = State::new(&[100, 4], 0, 5, 10, 0, 0);
        assert!(!s.over);
        // La pequeña está all-in con menos que la ciega: no hay nada que decidir.
        let s = State::new(&[5, 100], 0, 5, 10, 0, 0);
        assert!(s.showdown());
        // El ante deja a todos sin fichas.
        let s = State::new(&[5, 5, 5], 0, 5, 10, 5, 0);
        assert!(s.showdown());
        assert_eq!(s.pot(), 15);
    }

    /// Miles de manos al azar: nunca se crean ni se pierden fichas y siempre se termina.
    #[test]
    fn random_hands_conserve_chips() {
        let mut rng = Rng::new(1);
        for _ in 0..60_000 {
            let n = 2 + rng.below(9) as usize;
            let stacks: Vec<i32> = (0..n)
                .map(|_| {
                    let cap = if rng.below(3) == 0 { 30 } else { 1500 };
                    1 + rng.below(cap) as i32
                })
                .collect();
            let total: i32 = stacks.iter().sum();
            let (ante, bba) = (rng.below(3) as i32, if rng.below(4) == 0 { 10 } else { 0 });
            let mut s = State::new(&stacks, rng.below(n as u32) as u8, 5, 10, ante, bba);
            let mut steps = 0;
            while !s.over {
                let l = s.legal();
                assert!(s.can_act & bit(s.to_act) != 0);
                let a = match (rng.below(10), l.raise) {
                    (0, _) => Act::Fold,
                    (1..=3, Some((lo, hi))) => Act::RaiseTo(if rng.below(5) == 0 { hi } else { lo + rng.below((hi - lo).min(200) as u32 + 1) as i32 }),
                    _ if l.to_call > 0 => Act::Call,
                    _ => Act::Check,
                };
                s.try_apply(a).unwrap();
                steps += 1;
                assert!(steps < 5000);
                assert_eq!(total, s.stack[..n].iter().sum::<i32>() + s.pot());
                assert!(s.stack.iter().all(|&x| x >= 0));
            }
            let mut r = [0u16; MAXP];
            for x in r.iter_mut() {
                *x = 1 + rng.below(4) as u16;
            }
            assert_eq!(s.payouts(&r).iter().sum::<i32>(), s.pot());
        }
    }
}

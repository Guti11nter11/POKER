//! Jugadores para el simulador.

use farol_core::agent::{learn, Decision, Hand, Settings, Tally, Tracker};
use farol_core::cards::Card;
use farol_core::ctx::{options, N_ACT};
use farol_core::game::{Act, State};
use farol_core::human::{passive, Human};
use farol_core::model::Profile;
use farol_core::plan::Plan;
use farol_core::rng::Rng;

/// Lo que ve un jugador cuando le toca.
pub struct View<'a> {
    pub hand: &'a Hand,
    pub state: &'a State,
    pub hole: [Card; 2],
    /// Identidad de quien ocupa cada asiento.
    pub who: &'a [usize],
}

/// Tipos de jugada que se miden por separado. Farolear es subir con pocas opciones de ganar.
pub const MOVES: [&str; 4] = ["retirarse", "pasar/pagar", "subir", "farolear"];
/// Por debajo de esta probabilidad de ganar, subir cuenta como farol.
const BLUFF: f32 = 0.35;

/// Lo que esperaba ganar y lo que acabó ganando, por ronda y tipo de jugada.
#[derive(Clone, Default)]
pub struct Forecast(pub [[Gap; MOVES.len()]; 4]);

#[derive(Clone, Copy, Default)]
pub struct Gap {
    pub n: f64,
    pub expected: f64,
    pub real: f64,
    /// Suma de los cuadrados de la diferencia, para el error de la media.
    pub squares: f64,
}

impl Forecast {
    pub fn merge(&mut self, other: &Forecast) {
        for (a, b) in self.0.iter_mut().flatten().zip(other.0.iter().flatten()) {
            a.n += b.n;
            a.expected += b.expected;
            a.real += b.real;
            a.squares += b.squares;
        }
    }
}

pub trait Player: Send {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act;
    /// Fin de la mano. `won` es lo que ha cobrado cada asiento y `paid` lo que había puesto.
    fn end(&mut self, _hand: &Hand, _shown: &[Option<[Card; 2]>], _who: &[usize], _won: &[f64], _paid: &[i32]) {}
    fn forecast(&self) -> Option<&Forecast> {
        None
    }
}

impl Player for Human {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act {
        self.play(v.state, v.hole, &v.hand.board, rng)
    }
}

/// Todo al azar entre las opciones razonables.
pub struct Chaos;

impl Player for Chaos {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act {
        let o = options(v.state, 1.0);
        loop {
            let a = rng.below(N_ACT as u32) as usize;
            if o.has(a) {
                return o.act(a);
            }
        }
    }
}

/// Farol sin pensar en el momento: solo lo aprendido en el entrenamiento.
pub struct Book<'a>(pub &'a Plan);

impl Player for Book<'_> {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act {
        let mut h = v.hand.clone();
        h.hole = Some(v.hole);
        let s = v.state;
        let o = options(s, 1.0);
        let row = farol_core::agent::street_rows_for(self.0, &h.board, v.hole);
        let p = self.0.probs(farol_core::ctx::context(s), row, o.mask);
        let mut u = rng.f32();
        for a in 0..N_ACT {
            u -= p[a];
            if u < 0.0 && o.has(a) {
                return o.act(a);
            }
        }
        passive(s)
    }
}

/// Farol completo: rangos, simulaciones y aprendizaje de cada rival.
pub struct Farol<'a> {
    pub plan: &'a Plan,
    pub cfg: Settings,
    pub learns: bool,
    pub profiles: Vec<Profile>,
    /// Decisiones de la mano en curso: asiento, ronda, tipo, lo que esperaba y lo que ya había puesto.
    pending: Vec<(usize, usize, usize, f32, i32)>,
    forecast: Forecast,
}

impl<'a> Farol<'a> {
    pub fn new(plan: &'a Plan, cfg: Settings, learns: bool, people: usize) -> Self {
        Farol { plan, cfg, learns, profiles: vec![Profile::default(); people], pending: vec![], forecast: Forecast::default() }
    }

    fn table(&self, who: &[usize]) -> Vec<Profile> {
        who.iter().map(|&w| self.profiles[w].clone()).collect()
    }

    pub fn decide(&self, v: &View, seed: u64) -> Decision {
        let mut h = v.hand.clone();
        h.hero = v.state.to_act;
        h.hole = Some(v.hole);
        let mut t = Tracker::new(self.plan, &h, &self.table(v.who));
        t.replay(&h.actions).expect("historial válido");
        t.decide(&Settings { seed, ..self.cfg }, None, &mut Tally::default()).expect("decisión")
    }
}

impl Player for Farol<'_> {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act {
        let d = self.decide(v, rng.next_u64());
        let c = &d.choices[d.best];
        let kind = match c.act {
            Act::Fold => 0,
            Act::Check | Act::Call => 1,
            Act::RaiseTo(_) if d.equity < BLUFF && v.state.street > 0 => 3,
            Act::RaiseTo(_) => 2,
        };
        let seat = v.state.to_act as usize;
        self.pending.push((seat, v.state.street as usize, kind, c.ev, v.state.paid[seat]));
        c.act
    }

    fn forecast(&self) -> Option<&Forecast> {
        Some(&self.forecast)
    }

    fn end(&mut self, hand: &Hand, shown: &[Option<[Card; 2]>], who: &[usize], won: &[f64], paid: &[i32]) {
        for (seat, street, kind, expected, before) in self.pending.drain(..) {
            let real = (won[seat] - (paid[seat] - before) as f64) / hand.bb as f64;
            let expected = expected as f64 / hand.bb as f64;
            let t = &mut self.forecast.0[street][kind];
            t.n += 1.0;
            t.expected += expected;
            t.real += real;
            t.squares += (real - expected).powi(2);
        }
        if self.learns {
            let mut p = self.table(who);
            learn(self.plan, hand, shown, &mut p).expect("historial válido");
            for (&w, x) in who.iter().zip(p) {
                self.profiles[w] = x;
            }
        }
    }
}

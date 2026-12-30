//! Jugadores para el simulador.

use farol_core::agent::{learn, Decision, Hand, Settings, Tracker};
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

pub trait Player: Send {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act;
    fn end(&mut self, _hand: &Hand, _shown: &[Option<[Card; 2]>], _who: &[usize]) {}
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
}

impl<'a> Farol<'a> {
    pub fn new(plan: &'a Plan, cfg: Settings, learns: bool, people: usize) -> Self {
        Farol { plan, cfg, learns, profiles: vec![Profile::default(); people] }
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
        t.decide(&Settings { seed, ..self.cfg }, None).expect("decisión")
    }
}

impl Player for Farol<'_> {
    fn act(&mut self, v: &View, rng: &mut Rng) -> Act {
        let d = self.decide(v, rng.next_u64());
        d.choices[d.best].act
    }

    fn end(&mut self, hand: &Hand, shown: &[Option<[Card; 2]>], who: &[usize]) {
        if self.learns {
            let mut p = self.table(who);
            learn(self.plan, hand, shown, &mut p).expect("historial válido");
            for (&w, x) in who.iter().zip(p) {
                self.profiles[w] = x;
            }
        }
    }
}

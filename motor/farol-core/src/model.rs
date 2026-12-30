//! Modelo de cada rival: cómo se desvía de un jugador perfecto, aprendido de lo que hace.
//!
//! Partimos de que un rival elige sobre todo buenas jugadas, a veces jugadas casi igual de
//! buenas, y rara vez disparates (lo que cuesta cada error viene en el plan). Encima, cada
//! persona tiene inclinaciones: pagar de más, no retirarse nunca, subir a todas. Esas
//! inclinaciones se ajustan tras cada acción con una actualización bayesiana sencilla:
//! con pocas manos manda la suposición inicial, con muchas manda lo observado.

use crate::ctx::N_ACT;
use crate::game::{State, PREFLOP};
use crate::plan::{Plan, Probs, COST_LEVELS};
use serde::{Deserialize, Serialize};

/// Tipos de decisión: preflop sin subida, preflop ante subida, postflop sin apuesta, postflop ante apuesta.
pub const SPOTS: usize = 4;
/// Retirarse, pasar o pagar, apostar o subir.
pub const KINDS: usize = 3;

/// Errores creíbles: una acción que cuesta `c` botes conserva una fracción `exp(-c / HUMAN_ERROR)`.
const HUMAN_ERROR: f32 = 0.09;
/// Peso total de los errores frente a la jugada de libro para un rival desconocido.
const ERROR_WEIGHT: f32 = 0.22;

#[inline]
pub fn spot(s: &State) -> usize {
    let bet = s.to_call(s.to_act) > 0;
    match (s.street == PREFLOP, if s.street == PREFLOP { s.raises > 0 } else { bet }) {
        (true, false) => 0,
        (true, true) => 1,
        (false, false) => 2,
        (false, true) => 3,
    }
}

#[inline(always)]
pub fn kind(action: usize) -> usize {
    action.min(2)
}

/// Recuento de lo que ha hecho un jugador, para enseñarlo y clasificarlo.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Stats {
    pub hands: u32,
    /// Manos en las que puso dinero voluntariamente preflop.
    pub vpip: u32,
    /// Manos en las que subió preflop.
    pub pfr: u32,
    /// Apuestas y subidas postflop, y veces que pagó.
    pub bets: u32,
    pub calls: u32,
    /// Veces que afrontó una apuesta postflop y veces que se retiró.
    pub faced: u32,
    pub folded: u32,
    pub showdowns: u32,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Profile {
    /// Inclinación hacia cada tipo de acción en cada tipo de decisión (0 = neutra).
    pub lean: [[f32; KINDS]; SPOTS],
    /// Incertidumbre que queda sobre cada inclinación.
    pub var: [[f32; KINDS]; SPOTS],
    pub stats: Stats,
}

impl Default for Profile {
    /// Un aficionado cualquiera: entra y paga algo más de la cuenta.
    fn default() -> Self {
        Profile {
            lean: [[-0.2, 0.7, -0.1], [-0.3, 0.4, -0.1], [0.0, 0.1, -0.1], [-0.25, 0.3, -0.1]],
            var: [[1.0; KINDS]; SPOTS],
            stats: Stats::default(),
        }
    }
}

impl Profile {
    /// Un jugador perfecto: sin inclinaciones y sin aprendizaje.
    pub fn neutral() -> Self {
        Profile { lean: [[0.0; KINDS]; SPOTS], ..Default::default() }
    }

    /// Ajusta las inclinaciones tras ver una acción. `expected` es la probabilidad que el modelo
    /// daba a cada tipo de acción, promediada sobre las manos que podía tener.
    pub fn observe(&mut self, spot: usize, kind_seen: usize, expected: &[f32; KINDS]) {
        for k in 0..KINDS {
            let p = expected[k].clamp(0.0, 1.0);
            let v = &mut self.var[spot][k];
            // Suelo: siempre queda margen para que alguien cambie de estilo.
            *v = (1.0 / (1.0 / *v + p * (1.0 - p))).max(0.02);
            let grad = (k == kind_seen) as u8 as f32 - p;
            self.lean[spot][k] = (self.lean[spot][k] + *v * grad).clamp(-3.0, 3.0);
        }
    }

    /// Multiplicadores listos para `respond`.
    pub fn factors(&self) -> [[f32; KINDS]; SPOTS] {
        self.lean.map(|s| s.map(f32::exp))
    }

    /// Etiqueta legible del estilo. `None` mientras no haya manos suficientes.
    pub fn style(&self) -> Option<&'static str> {
        let s = &self.stats;
        if s.hands < 12 {
            return None;
        }
        let vpip = s.vpip as f32 / s.hands as f32;
        let aggression = (s.pfr + s.bets) as f32 / (s.calls + s.vpip).max(1) as f32;
        Some(match (vpip, aggression) {
            (v, a) if v > 0.45 && a > 0.9 => "maníaco: apuesta con casi todo",
            (v, _) if v > 0.45 => "suelto y pagador: entra y paga con demasiadas manos",
            (v, a) if v > 0.24 && a > 0.6 => "agresivo: juega bastantes manos y con iniciativa",
            (v, _) if v > 0.24 => "pasivo: entra a menudo y casi nunca sube",
            (v, _) if v < 0.13 => "muy cerrado: solo juega manos fuertes",
            (_, a) if a > 0.6 => "sólido: pocas manos y bien jugadas",
            _ => "cerrado y pasivo: si sube, suele tenerlo",
        })
    }
}

/// Probabilidad de cada acción de un rival con esa mano: la jugada de libro, más errores creíbles,
/// inclinado todo según su perfil.
#[inline]
pub fn respond(plan: &Plan, key: u32, slot: usize, row: usize, mask: u8, factors: &[f32; KINDS]) -> Probs {
    let t = plan.table(key);
    let mut p = crate::plan::normalize(t.row(slot, row), mask);
    let costs = t.cost_row(slot, row);
    let lut = error_lut();
    let mut sum = 0.0;
    for a in 0..N_ACT {
        if mask >> a & 1 == 1 {
            p[a] = (p[a] + ERROR_WEIGHT * lut[(costs[a] & 7) as usize]) * factors[kind(a)];
            sum += p[a];
        }
    }
    let inv = 1.0 / sum;
    p.map(|x| x * inv)
}

fn error_lut() -> &'static [f32; 8] {
    static L: std::sync::OnceLock<[f32; 8]> = std::sync::OnceLock::new();
    L.get_or_init(|| COST_LEVELS.map(|c| (-c / HUMAN_ERROR).exp().max(0.012)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn learns_a_calling_station() {
        let mut p = Profile::default();
        let base = [0.5, 0.4, 0.1];
        for _ in 0..60 {
            // Lo que espera el modelo cambia a medida que aprende.
            let w: Vec<f32> = (0..KINDS).map(|k| base[k] * p.lean[3][k].exp()).collect();
            let z: f32 = w.iter().sum();
            p.observe(3, 1, &[w[0] / z, w[1] / z, w[2] / z]);
        }
        assert!(p.lean[3][1] > 1.0 && p.lean[3][0] < -0.5, "{:?}", p.lean[3]);
        assert_eq!(p.lean[0], Profile::default().lean[0], "solo cambia el tipo de decisión observado");
    }

    #[test]
    fn few_observations_barely_move() {
        let mut p = Profile::neutral();
        p.observe(1, 2, &[0.7, 0.2, 0.1]);
        assert!(p.lean[1][2] > 0.0 && p.lean[1][2] < 1.0);
    }

    #[test]
    fn style_labels() {
        let mut p = Profile::default();
        assert_eq!(p.style(), None);
        p.stats = Stats { hands: 50, vpip: 35, pfr: 2, calls: 40, bets: 4, ..Default::default() };
        assert!(p.style().unwrap().starts_with("suelto"));
        p.stats = Stats { hands: 50, vpip: 4, pfr: 3, calls: 2, bets: 3, ..Default::default() };
        assert!(p.style().unwrap().starts_with("muy cerrado"));
    }
}

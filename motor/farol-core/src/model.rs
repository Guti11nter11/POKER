//! Modelo de cada rival: cómo se desvía de un jugador perfecto, aprendido de lo que hace.
//!
//! Partimos de que un rival elige sobre todo buenas jugadas, a veces jugadas casi igual de
//! buenas, y rara vez disparates (lo que cuesta cada error viene en el plan). Encima, cada
//! persona tiene inclinaciones: pagar de más, no retirarse nunca, subir a todas. Esas
//! inclinaciones se ajustan tras cada acción con una actualización bayesiana sencilla:
//! con pocas manos manda la suposición inicial, con muchas manda lo observado.

use crate::ctx::N_ACT;
use crate::game::{bit, State, PREFLOP, RIVER};
use crate::hands::{river_level, K_POST};
use crate::human::hand_order;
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

/// Una apuesta mucho mayor que las que se practicaron al entrenar, vista por quien tiene que responder.
///
/// El plan nunca vio, por ejemplo, abrir con 100 ciegas de golpe: su respuesta en ese caso sale de
/// apuestas normales y paga de más. Aquí se corrige: sigue la parte de las manos que pide el precio.
#[derive(Clone, Copy, Debug)]
pub struct Oversize {
    /// Cuánto manda esta corrección frente al plan (1 = del todo).
    weight: f32,
    /// Parte de las manos, empezando por las mejores, con la que se sigue jugando.
    share: f32,
}

#[inline]
fn ramp(x: f32, from: f32, to: f32) -> f32 {
    ((x - from) / (to - from)).clamp(0.0, 1.0)
}

impl Oversize {
    /// ¿Es desmesurada la apuesta que afronta quien tiene el turno?
    #[inline]
    pub fn facing(s: &State) -> Option<Oversize> {
        let p = s.to_act;
        if s.raises == 0 || p == s.aggressor {
            return None;
        }
        let tc = s.to_call(p) as f32;
        Oversize::new(s, s.aggressor, tc, s.total(p).min(s.total(s.aggressor)), s.raises, s.callers)
    }

    /// ¿Lo sería la subida hasta `to` de quien tiene el turno?
    pub fn raising(s: &State, to: i32) -> Option<Oversize> {
        let p = s.to_act;
        let rival = (0..s.n).filter(|&q| q != p && s.can_act & bit(q) != 0).max_by_key(|&q| s.total(q))?;
        let mut t = s.clone();
        t.bet[p as usize] = to;
        t.paid[p as usize] += to - s.bet[p as usize];
        let tc = (to - s.bet[rival as usize]).min(s.stack[rival as usize]) as f32;
        Oversize::new(&t, p, tc, s.total(p).min(s.total(rival)), s.raises + 1, 0)
    }

    #[inline]
    fn new(s: &State, bettor: u8, tc: f32, eff: i32, raises: u8, callers: u8) -> Option<Oversize> {
        let crowd = 0.6f32.powi(callers as i32);
        // Lo que hay en juego aparte de la apuesta del agresor.
        let others = (s.pot() - s.bet[bettor as usize]) as f32;
        if s.street != PREFLOP {
            // En botes. Al entrenar se llegó a unas dos veces y media.
            let times = tc / others.max(1.0);
            let weight = ramp(times, 3.0, 6.0);
            // Algo más de lo que pide el precio: quien llega aquí suele llevar algo mejor que una mano al azar.
            return (weight > 0.0).then(|| Oversize { weight, share: crowd * (1.0 + times).powf(-0.8) });
        }
        let bb = s.bb as f32;
        let eff = eff as f32 / bb;
        let tc = tc / bb;
        // Hasta esas fichas el plan sí practicó el todo dentro.
        let weight = match raises {
            1 => ramp(eff, 28.0, 32.0) * ramp(tc, 10.0, 20.0),
            2 => ramp(eff, 45.0, 50.0) * ramp(tc, 20.0, 35.0),
            _ => 0.0,
        };
        (weight > 0.0).then(|| {
            // Cuanto más dinero hay ya en juego aparte de la subida, más compensa pagar.
            let risk = tc * (1.5 / (others / bb).max(1.5)).sqrt();
            // A quien abre con muchos por hablar se le supone mejor mano, y se le paga con menos.
            let seat = if raises == 1 { (3.0 / (2.0 + s.opener_behind.max(1) as f32)).powf(0.7) } else { 1.0 };
            Oversize { weight, share: crowd * seat * 0.32 * (10.0 / risk).powf(0.8) }
        })
    }

    /// Mezcla la respuesta del plan con la que pide el precio.
    pub fn correct(&self, p: &mut Probs, mask: u8, rank: f32, factors: &[f32; KINDS]) {
        if mask & 1 == 0 {
            return;
        }
        // Quien paga de más con apuestas normales también paga de más aquí, pero con tanto en juego
        // la manía pesa menos.
        let taste = (factors[1] / factors[0]).sqrt().clamp(0.5, 3.0);
        let go = below(rank, (self.share * taste).min(0.95));
        let raise: f32 = p[2..].iter().sum();
        let up = raise / (raise + p[1]).max(1e-9);
        let k = 1.0 - self.weight;
        for (a, x) in p.iter_mut().enumerate() {
            let want = match a {
                0 => 1.0 - go,
                1 => go * (1.0 - up),
                _ => go * up * *x / raise.max(1e-9),
            };
            *x = k * *x + self.weight * want;
        }
    }

    /// Cuánto encaja una mano con haber hecho una subida así: suelen ser manos buenas, pero hay faroles.
    pub fn fits(&self, rank: f32) -> f32 {
        1.0 - self.weight * 0.85 * (1.0 - below(rank, (2.5 * self.share).min(1.0)))
    }
}

/// Paso suave de 1 a 0 alrededor de `share`.
fn below(rank: f32, share: f32) -> f32 {
    1.0 / (1.0 + ((rank - share) / (0.12 * share + 0.004)).exp())
}

/// Puesto de una mano entre todas las posibles según su grupo: 0 = la mejor, 1 = la peor.
pub fn row_rank(street: u8, row: usize) -> f32 {
    static T: std::sync::OnceLock<[[f32; K_POST]; 2]> = std::sync::OnceLock::new();
    if street == PREFLOP {
        return hand_order()[row.min(168)];
    }
    let t = T.get_or_init(|| {
        // Flop y turn: medido sobre todos los flops y 200 turns (los grupos van de peor a mejor).
        let points = [(0.0, 1.0), (33.0, 0.463), (48.0, 0.225), (53.0, 0.13), (58.0, 0.052), (63.0, 0.003)];
        let early = std::array::from_fn(|r| {
            let i = (1..points.len()).find(|&i| r as f32 <= points[i].0).unwrap_or(points.len() - 1);
            let ((x0, y0), (x1, y1)) = (points[i - 1], points[i]);
            y0 + (y1 - y0) * (r as f32 - x0) / (x1 - x0)
        });
        [early, std::array::from_fn(|r| 1.0 - river_level(r))]
    });
    t[(street == RIVER) as usize][row.min(K_POST - 1)]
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

//! La manera de jugar que elige la persona: más seguridad o más riesgo, faroles y manos que juega.
//!
//! De serie todo está a cero y Farol hace siempre lo que más gana. Lo demás es una inclinación con
//! tope: puede preferir una jugada algo peor, pero nunca regalar más de lo que dice `allowance`.

use crate::model::{Profile, KINDS, SPOTS};
use serde::Deserialize;

#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Style {
    /// De -2 (muy seguro) a 2 (muy atrevido).
    pub risk: i8,
    /// Menos faroles (-1), los justos (0) o más (1).
    pub bluffs: i8,
    /// Pocas manos (-1), las justas (0) o muchas (1).
    pub hands: i8,
}

/// Lo que hace falta saber de una opción para inclinarse por ella. En ciegas grandes.
#[derive(Clone, Copy, Debug)]
pub struct Traits {
    pub variance: f32,
    pub folds: bool,
    pub raises: bool,
}

impl Style {
    pub fn is_standard(&self) -> bool {
        *self == Style::default()
    }

    /// Lo máximo que se puede ceder de media en una decisión, en ciegas.
    pub fn allowance(&self, pot: f32) -> f32 {
        let (fixed, share) = match self.risk.abs() {
            0 => (0.0, 0.0),
            1 => (0.25, 0.03),
            _ => (0.6, 0.07),
        };
        let extra = (self.bluffs != 0) as u8 as f32 * 0.05 * pot;
        let entry = if self.hands != 0 { 0.3 } else { 0.0 };
        (fixed + share * pot).max(extra).max(entry)
    }

    /// Ciegas que se suman al valor de una opción. `entering` es decidir si se entra en la mano, y
    /// `weak`, que al enseñar cartas se perdería casi siempre.
    pub fn bonus(&self, t: Traits, pot: f32, entering: bool, weak: bool) -> f32 {
        // Ganancia media menos (o más) la mitad de la varianza: la forma clásica de medir el riesgo.
        let taste = [0.0, 0.0006, 0.002][self.risk.unsigned_abs().min(2) as usize] * self.risk.signum() as f32;
        let mut x = taste * t.variance / 2.0;
        if t.raises && weak {
            x += 0.05 * pot * self.bluffs.signum() as f32;
        }
        if entering && !t.folds {
            x += 0.3 * self.hands.signum() as f32;
        }
        x
    }
}

/// Cómo son en general los amigos, para los rivales de los que aún se sabe poco. Se suma a lo aprendido
/// y pierde peso a medida que se les ve jugar.
pub fn lean_towards(p: &mut Profile, friends: &str) {
    let shift: [[f32; KINDS]; SPOTS] = match friends {
        "pagan" => [[-0.3, 0.6, -0.3], [-0.6, 0.6, -0.2], [0.0, 0.2, -0.3], [-0.6, 0.5, -0.2]],
        "serios" => [[0.4, -0.7, 0.2], [0.4, -0.4, 0.1], [0.0, -0.1, 0.1], [0.3, -0.3, 0.1]],
        "locos" => [[-0.4, 0.1, 0.7], [-0.5, 0.1, 0.6], [0.0, -0.2, 0.6], [-0.4, 0.1, 0.6]],
        _ => return,
    };
    for (s, row) in shift.iter().enumerate() {
        for (k, x) in row.iter().enumerate() {
            p.lean[s][k] = (p.lean[s][k] + x * p.var[s][k].min(1.0)).clamp(-3.0, 3.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_is_known_beats_the_first_guess() {
        let mut fresh = Profile::default();
        let mut known = Profile { var: [[0.05; KINDS]; SPOTS], ..Profile::default() };
        let base = fresh.lean[3][1];
        lean_towards(&mut fresh, "pagan");
        lean_towards(&mut known, "pagan");
        assert!(fresh.lean[3][1] - base > 10.0 * (known.lean[3][1] - base));
        let mut same = Profile::default();
        lean_towards(&mut same, "normales");
        assert_eq!(same, Profile::default());
    }
}
